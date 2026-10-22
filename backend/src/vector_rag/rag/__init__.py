"""Vector RAG capability package powered by Haystack and Qdrant."""

from .contracts import (
    VectorAnswerRequest,
    VectorAnswerResponse,
    VectorCapabilitiesResponse,
    VectorCitation,
    VectorEvidence,
    VectorEvidenceLocator,
    VectorRetrievalMode,
    VectorRetrievalTrace,
    VectorSearchFilters,
    VectorSearchRequest,
    VectorSearchResponse,
)
from .pipeline import VectorRAGService

__all__ = [
    "VectorAnswerRequest",
    "VectorAnswerResponse",
    "VectorCapabilitiesResponse",
    "VectorCitation",
    "VectorEvidence",
    "VectorEvidenceLocator",
    "VectorRAGService",
    "VectorRetrievalMode",
    "VectorRetrievalTrace",
    "VectorSearchFilters",
    "VectorSearchRequest",
    "VectorSearchResponse",
]
