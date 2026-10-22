"""Authenticated HTTP and SSE endpoints for the Vector RAG capability layer."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from .api_support import Runtime, User
from .core.errors import VectorError
from .rag import (
    VectorAnswerRequest,
    VectorAnswerResponse,
    VectorCapabilitiesResponse,
    VectorSearchRequest,
    VectorSearchResponse,
)

router = APIRouter(prefix="/v1/rag", tags=["Vector RAG"])


@router.get("/capabilities", response_model=VectorCapabilitiesResponse)
async def rag_capabilities(user: User, runtime: Runtime) -> VectorCapabilitiesResponse:
    """Return configured Vector RAG retrieval, rerank, and LLM capabilities."""
    _ = user
    return runtime.rag.capabilities()


@router.post("/search", response_model=VectorSearchResponse)
async def rag_search(
    body: VectorSearchRequest, user: User, runtime: Runtime
) -> VectorSearchResponse:
    """Run owner-scoped Vector retrieval via Haystack and Qdrant with PG visibility verification."""
    return await runtime.rag.search(user, body)


@router.post("/answer", response_model=VectorAnswerResponse)
async def rag_answer(
    body: VectorAnswerRequest, user: User, runtime: Runtime
) -> VectorAnswerResponse:
    """Retrieve verified Vector evidences and generate a citation-checked grounded answer."""
    return await runtime.rag.answer(user, body)


@router.post("/answer/stream")
async def rag_answer_stream(body: VectorAnswerRequest, user: User, runtime: Runtime):
    """Stream Vector evidences, answer deltas, and final verified citations over SSE."""
    if not runtime.rag.llm.enabled:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    return StreamingResponse(
        runtime.rag.stream_answer(user, body),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
