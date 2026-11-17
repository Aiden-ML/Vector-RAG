"""Authenticated HTTP and SSE endpoints for Vector Agent, Workspace, Skills, and Task Queue."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from .agent import (
    VectorAgentBranchRequest,
    VectorAgentCapabilitiesResponse,
    VectorAgentChatRequest,
    VectorAgentChatResponse,
    VectorAgentContinueRequest,
    VectorAgentInvocationsResponse,
    VectorAgentMemoryInput,
    VectorAgentMemoryItem,
    VectorAgentPermissionsResponse,
    VectorAgentSessionDetail,
    VectorAgentSessionSummary,
    VectorAgentSkillItem,
    VectorAgentTaskDetail,
    VectorAgentTaskSummary,
    VectorWorkspaceFileWriteRequest,
)
from .agent.memory_queue import (
    cancel_agent_task,
    enqueue_agent_task,
    get_agent_task,
    list_agent_tasks,
)
from .agent.workspace import (
    build_workspace_tree,
    delete_workspace_artifact,
    read_workspace_file,
    write_workspace_artifact,
)
from .api_support import Runtime, User
from .core.errors import VectorError

router = APIRouter(prefix="/v1/agent", tags=["Vector Agent"])


@router.get("/capabilities", response_model=VectorAgentCapabilitiesResponse)
async def agent_capabilities(user: User, runtime: Runtime) -> VectorAgentCapabilitiesResponse:
    """Return active Vector Agent capabilities, tools, subagents, skills, and MCP servers."""
    return await runtime.agent.capabilities_for_user(user)


@router.get("/skills", response_model=list[VectorAgentSkillItem])
async def agent_skills(user: User, runtime: Runtime) -> list[VectorAgentSkillItem]:
    """List progressive-disclosure Vector Skills loaded for the Agent runtime."""
    _ = user
    return runtime.agent.list_skills()


@router.get("/permissions", response_model=VectorAgentPermissionsResponse)
async def agent_permissions(user: User, runtime: Runtime) -> VectorAgentPermissionsResponse:
    """Return Agno-native 4-tier permission modes, approval/pause types, tool risks, and guardrails."""
    _ = user
    return runtime.agent.permissions_schema()


@router.get("/invocations", response_model=VectorAgentInvocationsResponse)
async def agent_invocations(user: User, runtime: Runtime) -> VectorAgentInvocationsResponse:
    """Return owner-scoped '@' mentions (subagent/database/knowledge_base) and '/' commands (skill/mcp)."""
    return await runtime.agent.list_invocations(user)


@router.post("/chat", response_model=VectorAgentChatResponse)
async def agent_chat(
    body: VectorAgentChatRequest, user: User, runtime: Runtime
) -> VectorAgentChatResponse:
    """Execute one owner-scoped stateful Vector Agent turn (auto/rag_first/sql_first/plan/goal)."""
    return await runtime.agent.chat(user, body)


@router.post("/runs/{run_id}/continue", response_model=VectorAgentChatResponse)
async def agent_continue_run(
    run_id: str,
    body: VectorAgentContinueRequest,
    user: User,
    runtime: Runtime,
) -> VectorAgentChatResponse:
    """Approve or reject paused Agno tool confirmation requirements and resume the run."""
    return await runtime.agent.continue_run(user, run_id, body)


@router.post("/chat/stream")
async def agent_chat_stream(body: VectorAgentChatRequest, user: User, runtime: Runtime):
    """Stream Vector Agent tool steps, plan steps, answer deltas, and verified citations over SSE."""
    if not runtime.agent.llm_enabled and await runtime.agent.resolve_user_model(user) is None:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    # Pre-validate explicit /skill and /mcp invocations before committing HTTP 200 SSE headers
    runtime.agent._resolve_turn_invocations(body)
    return StreamingResponse(
        runtime.agent.stream_chat(user, body),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/tasks", response_model=VectorAgentTaskSummary, status_code=202)
async def submit_agent_task(
    body: VectorAgentChatRequest, user: User, runtime: Runtime
) -> VectorAgentTaskSummary:
    """Submit a long-running Agent / Plan / Goal job to PostgreSQL SKIP LOCKED task queue."""
    return await enqueue_agent_task(runtime, user, body)


@router.get("/tasks", response_model=list[VectorAgentTaskSummary])
async def list_tasks(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorAgentTaskSummary]:
    """List background Vector Agent tasks owned by the authenticated user."""
    return await list_agent_tasks(runtime, user, limit=limit)


@router.get("/tasks/{task_id}", response_model=VectorAgentTaskDetail)
async def get_task(task_id: UUID, user: User, runtime: Runtime) -> VectorAgentTaskDetail:
    """Inspect status and persisted output of one owned background Agent task."""
    return await get_agent_task(runtime, user, task_id)


@router.delete("/tasks/{task_id}")
async def cancel_task(task_id: UUID, user: User, runtime: Runtime) -> dict:
    """Cancel a pending or running owned background Agent task."""
    return await cancel_agent_task(runtime, user, task_id)


@router.get("/workspace/tree")
async def workspace_tree(
    user: User,
    runtime: Runtime,
    scope: Literal["all", "knowledge", "artifacts"] = Query(default="all"),
    prefix: str = Query(default="", max_length=300),
) -> dict:
    """Return nested folder tree JSON for frontend repository/document & artifact preview."""
    return await build_workspace_tree(runtime, user, scope=scope, prefix=prefix)


@router.get("/workspace/file")
async def workspace_read_file(
    user: User,
    runtime: Runtime,
    scope: Literal["knowledge", "artifacts"] = Query(default="knowledge"),
    path: str = Query(min_length=1, max_length=400),
    doc_id: UUID | None = Query(default=None),
    start_line: int = Query(default=1, ge=1, le=100_000),
    end_line: int = Query(default=200, ge=1, le=100_500),
) -> dict:
    """Preview bounded lines of a knowledge file or sandbox artifact."""
    return await read_workspace_file(
        runtime,
        user,
        scope=scope,
        path=path,
        doc_id=doc_id,
        start_line=start_line,
        end_line=end_line,
    )


@router.put("/workspace/file")
async def workspace_write_file(
    body: VectorWorkspaceFileWriteRequest, user: User, runtime: Runtime
) -> dict:
    """Write a UTF-8 file strictly inside the authenticated user's artifacts sandbox."""
    return write_workspace_artifact(runtime, user, path=body.path, content=body.content)


@router.delete("/workspace/file")
async def workspace_delete_file(
    user: User,
    runtime: Runtime,
    path: str = Query(min_length=1, max_length=400),
) -> dict:
    """Delete an owned file from the user's artifacts sandbox."""
    return delete_workspace_artifact(runtime, user, path=path)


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


@router.post(
    "/sessions/{session_id}/branch", response_model=VectorAgentSessionDetail, status_code=201
)
async def branch_agent_session(
    session_id: str,
    body: VectorAgentBranchRequest,
    user: User,
    runtime: Runtime,
) -> VectorAgentSessionDetail:
    """Fork an owned conversation from a specific run_id or run_index into a new branch session."""
    return await runtime.agent.branch_session(user, session_id, body)


@router.get("/sessions/{session_id}/branches", response_model=list[VectorAgentSessionSummary])
async def list_agent_session_branches(
    session_id: str,
    user: User,
    runtime: Runtime,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[VectorAgentSessionSummary]:
    """List all child conversation branches forked from an owned parent session."""
    return await runtime.agent.list_branches(user, session_id, limit=limit, offset=offset)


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
