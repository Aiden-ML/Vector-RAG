"""Typed request, evidence, citation and trace contracts for Vector RAG."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input

VectorRetrievalMode = Literal["hybrid", "dense", "sparse"]
VectorSourceType = Literal["file", "code", "database"]
VectorAnswerStatus = Literal["succeeded", "partial", "insufficient_evidence"]


class VectorEvidenceLocator(BaseModel):
    """Exact source coordinates preserved from the Vector Data Platform."""

    file_path: str
    heading: str | None = None
    page_number: int | None = None
    line_start: int = 1
    line_end: int = 1
    row_key: str | None = None


class VectorEvidence(BaseModel):
    """Normalized Vector retrieval evidence item (never exposes raw Haystack/Qdrant types)."""

    ref_id: str
    chunk_id: UUID
    parent_id: UUID
    doc_id: UUID
    source_id: UUID
    source_type: VectorSourceType
    version: int
    score: float
    rerank_score: float | None = None
    content: str
    parent_content: str | None = None
    locator: VectorEvidenceLocator
    parent_locator: VectorEvidenceLocator | None = None


class VectorSearchFilters(Input):
    """Optional owner-scoped narrowing filters pushed into Qdrant pre-filtering."""

    source_ids: list[UUID] | None = Field(default=None, max_length=50)
    source_types: list[VectorSourceType] | None = Field(default=None, max_length=3)
    doc_ids: list[UUID] | None = Field(default=None, max_length=100)


class VectorSearchRequest(Input):
    """Parameters for Vector hybrid/dense/sparse retrieval via Haystack."""

    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)
    candidate_k: int = Field(default=20, ge=1, le=100)
    mode: VectorRetrievalMode = "hybrid"
    use_rerank: bool = False
    include_parent: bool = True
    rewrite_query: bool = False
    min_score: float | None = Field(default=None, ge=0.0)
    filters: VectorSearchFilters | None = None

    @model_validator(mode="after")
    def validate_bounds(self):
        if not self.query.strip():
            raise ValueError("Query must not be blank")
        if self.candidate_k < self.top_k:
            self.candidate_k = self.top_k
        return self


class VectorRetrievalTrace(BaseModel):
    """Operational metrics and timings for a single Vector retrieval execution."""

    original_query: str
    effective_query: str
    mode: VectorRetrievalMode
    candidate_count: int
    visible_count: int
    returned_count: int
    rerank_applied: bool
    parent_hydrated: bool
    rewrite_ms: int = 0
    embed_ms: int = 0
    search_ms: int = 0
    visibility_ms: int = 0
    rerank_ms: int = 0
    total_ms: int = 0


class VectorSearchResponse(BaseModel):
    """Standard Vector retrieval response shared by HTTP, MCP, and evaluation callers."""

    query: str
    effective_query: str
    evidences: list[VectorEvidence]
    trace: VectorRetrievalTrace
    warnings: list[str] = Field(default_factory=list)


class VectorCitation(BaseModel):
    """Verified evidence citation extracted from a Vector RAG answer."""

    ref_id: str
    chunk_id: UUID
    doc_id: UUID
    version: int
    locator: VectorEvidenceLocator


class VectorAnswerRequest(VectorSearchRequest):
    """Parameters for Vector grounded RAG answer generation."""

    system_prompt: str | None = Field(default=None, max_length=4000)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    temperature: float = Field(default=0.1, ge=0.0, le=1.5)
    strict_citations: bool = True


class VectorTokenUsage(BaseModel):
    """Observed LLM token counts when reported by the upstream provider."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class VectorAnswerResponse(BaseModel):
    """Grounded Vector RAG response with verified citations and retrieval trace."""

    status: VectorAnswerStatus
    query: str
    effective_query: str
    answer: str
    citations: list[VectorCitation]
    invalid_citations: list[str] = Field(default_factory=list)
    evidences: list[VectorEvidence]
    trace: VectorRetrievalTrace
    usage: VectorTokenUsage = Field(default_factory=VectorTokenUsage)
    warnings: list[str] = Field(default_factory=list)


class VectorCapabilitiesResponse(BaseModel):
    """Public capability summary of the Vector RAG engine (zero secrets)."""

    engine: str = "Vector RAG (Haystack + Qdrant)"
    haystack_version: str
    collection: str
    embedding_model: str
    dense_dimensions: int
    retrieval_modes: list[VectorRetrievalMode]
    rerank_enabled: bool
    rerank_model: str | None = None
    llm_enabled: bool
    llm_model: str | None = None
    pipeline_components: list[str]
