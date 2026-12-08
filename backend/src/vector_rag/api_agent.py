"""Authenticated HTTP and SSE endpoints for Vector Agent (Agno-backed)."""

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from .agent import (
    VectorAgentCapabilitiesResponse,
    VectorAgentChatRequest,
    VectorAgentChatResponse,
    VectorAgentMemoryInput,
    VectorAgentMemoryItem,
    VectorAgentSessionDetail,
    VectorAgentSessionSummary,
)
from .api_support import Runtime, User
from .core.errors import VectorError

router = APIRouter(prefix="/v1/agent", tags=["Vector Agent"])


@router.get("/capabilities", response_model=VectorAgentCapabilitiesResponse)
async def agent_capabilities(user: User, runtime: Runtime) -> VectorAgentCapabilitiesResponse:
    """Return active Vector Agent capabilities, tools, and PostgreSQL schema."""
    _ = user
    return runtime.agent.capabilities()


@router.post("/chat", response_model=VectorAgentChatResponse)
async def agent_chat(
    body: VectorAgentChatRequest, user: User, runtime: Runtime
) -> VectorAgentChatResponse:
    """Execute one owner-scoped stateful Vector Agent turn."""
    return await runtime.agent.chat(user, body)


@router.post("/chat/stream")
async def agent_chat_stream(body: VectorAgentChatRequest, user: User, runtime: Runtime):
    """Stream Vector Agent tool steps, answer deltas, and verified citations over SSE."""
    if not runtime.agent.llm_enabled:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    return StreamingResponse(
        runtime.agent.stream_chat(user, body),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions", response_model=list[VectorAgentSessionSummary])
async def list_agent_sessions(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
    page: int = Query(default=1, ge=1, le=1000),
) -> list[VectorAgentSessionSummary]:
    """List persisted Vector Agent sessions owned by the authenticated user."""
    return await runtime.agent.list_sessions(user, limit=limit, page=page)


@router.get("/sessions/{session_id}", response_model=VectorAgentSessionDetail)
async def get_agent_session(
    session_id: str, user: User, runtime: Runtime
) -> VectorAgentSessionDetail:
    """Inspect messages and metadata for one owned Vector Agent session."""
    return await runtime.agent.get_session(user, session_id)


@router.delete("/sessions/{session_id}")
async def delete_agent_session(session_id: str, user: User, runtime: Runtime) -> dict:
    """Delete one owned Vector Agent session."""
    return await runtime.agent.delete_session(user, session_id)


@router.get("/memories", response_model=list[VectorAgentMemoryItem])
async def list_agent_memories(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorAgentMemoryItem]:
    """List cross-session Vector user memories stored in PostgreSQL."""
    return await runtime.agent.list_memories(user, limit=limit)


@router.post("/memories", response_model=VectorAgentMemoryItem, status_code=201)
async def create_agent_memory(
    body: VectorAgentMemoryInput, user: User, runtime: Runtime
) -> VectorAgentMemoryItem:
    """Manually add a persisted Vector user memory entry."""
    return await runtime.agent.upsert_memory(user, body)


@router.delete("/memories/{memory_id}")
async def delete_agent_memory(memory_id: str, user: User, runtime: Runtime) -> dict:
    """Delete an owned Vector user memory entry."""
    return await runtime.agent.delete_memory(user, memory_id)
