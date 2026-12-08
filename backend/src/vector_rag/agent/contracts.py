"""Typed request, session, memory, tool-step and chat contracts for Vector Agent."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input
from ..rag.contracts import (
    VectorCitation,
    VectorEvidence,
    VectorSearchFilters,
    VectorTokenUsage,
)

VectorAgentMode = Literal["auto", "rag_first", "sql_first"]
VectorAgentStatus = Literal["succeeded", "partial"]


class VectorAgentChatRequest(Input):
    """Input payload for synchronous or SSE streaming Vector Agent turns."""

    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    mode: VectorAgentMode = "auto"
    top_k: int = Field(default=5, ge=1, le=20)
    use_rerank: bool = False
    rewrite_query: bool = False
    strict_citations: bool = True
    enable_memory: bool = True
    filters: VectorSearchFilters | None = None

    @model_validator(mode="after")
    def validate_message(self):
        if not self.message.strip():
            raise ValueError("Message must not be blank")
        return self


class VectorAgentToolStep(BaseModel):
    """Sanitized execution trace of one tool call inside a Vector Agent turn."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["succeeded", "blocked", "failed"]
    duration_ms: int = 0
    summary: str = ""


class VectorSQLReceipt(BaseModel):
    """Audited read-only SQL result reference produced during a Vector Agent turn."""

    ref_id: str
    connection_id: UUID
    columns: list[str]
    row_count: int
    duration_ms: int


class VectorAgentChatResponse(BaseModel):
    """Grounded Vector Agent turn output with tool steps, citations, and usage."""

    status: VectorAgentStatus
    session_id: str
    run_id: str | None = None
    mode: VectorAgentMode
    answer: str
    citations: list[VectorCitation] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    sql_citations: list[str] = Field(default_factory=list)
    evidences: list[VectorEvidence] = Field(default_factory=list)
    sql_receipts: list[VectorSQLReceipt] = Field(default_factory=list)
    steps: list[VectorAgentToolStep] = Field(default_factory=list)
    usage: VectorTokenUsage = Field(default_factory=VectorTokenUsage)
    warnings: list[str] = Field(default_factory=list)


class VectorAgentSessionSummary(BaseModel):
    """Owner-scoped Vector Agent session metadata stored in PostgreSQL."""

    session_id: str
    title: str | None = None
    created_at: int | None = None
    updated_at: int | None = None
    run_count: int = 0


class VectorAgentSessionMessage(BaseModel):
    """Normalized user/assistant message from a stored Vector Agent session."""

    role: str
    content: str
    created_at: int | None = None


class VectorAgentSessionDetail(VectorAgentSessionSummary):
    """Session summary plus persisted turn messages."""

    messages: list[VectorAgentSessionMessage] = Field(default_factory=list)


class VectorAgentMemoryInput(Input):
    """Create or update a persisted Vector user memory entry."""

    memory: str = Field(min_length=1, max_length=2000)
    topics: list[str] = Field(default_factory=list, max_length=10)


class VectorAgentMemoryItem(BaseModel):
    """Persisted cross-session Vector user memory stored in PostgreSQL."""

    memory_id: str
    memory: str
    topics: list[str] = Field(default_factory=list)
    updated_at: int | None = None


class VectorAgentCapabilitiesResponse(BaseModel):
    """Public capability summary of the Vector Agent runtime (zero secrets)."""

    engine: str = "Vector Agent (Agno + Haystack + Qdrant)"
    agno_version: str
    db_schema: str
    llm_enabled: bool
    llm_model: str | None = None
    memory_enabled: bool = True
    modes: list[VectorAgentMode]
    tools: list[str]
