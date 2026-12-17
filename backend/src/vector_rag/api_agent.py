"""提供 Agent 对话、工作区、技能和后台任务的鉴权 HTTP 与 SSE 接口。"""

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
from .agent.contracts import VectorSessionPatch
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
    """返回当前可用的 Agent 能力、工具、子智能体、技能和 MCP 服务。"""
    return await runtime.agent.capabilities_for_user(user)


@router.get("/skills", response_model=list[VectorAgentSkillItem])
async def agent_skills(user: User, runtime: Runtime) -> list[VectorAgentSkillItem]:
    """列出 Agent 已加载的技能，具体指令按需读取。"""
    _ = user
    return runtime.agent.list_skills()


@router.get("/permissions", response_model=VectorAgentPermissionsResponse)
async def agent_permissions(user: User, runtime: Runtime) -> VectorAgentPermissionsResponse:
    """返回四档权限、审批规则、工具风险和固定限制。"""
    _ = user
    return runtime.agent.permissions_schema()


@router.get("/invocations", response_model=VectorAgentInvocationsResponse)
async def agent_invocations(user: User, runtime: Runtime) -> VectorAgentInvocationsResponse:
    """返回当前账户可用的资源引用和命令。"""
    return await runtime.agent.list_invocations(user)


@router.post("/chat", response_model=VectorAgentChatResponse)
async def agent_chat(
    body: VectorAgentChatRequest, user: User, runtime: Runtime
) -> VectorAgentChatResponse:
    """同步执行当前账户的一轮有状态对话。"""
    return await runtime.agent.chat(user, body)


@router.post("/runs/{run_id}/continue", response_model=VectorAgentChatResponse)
async def agent_continue_run(
    run_id: str,
    body: VectorAgentContinueRequest,
    user: User,
    runtime: Runtime,
) -> VectorAgentChatResponse:
    """提交工具审批决定并继续暂停的运行。"""
    return await runtime.agent.continue_run(user, run_id, body)


@router.post("/chat/stream")
async def agent_chat_stream(body: VectorAgentChatRequest, user: User, runtime: Runtime):
    """通过 SSE 返回工具和计划步骤、回答增量以及核验后的引用。"""
    if not runtime.agent.llm_enabled and await runtime.agent.resolve_user_model(user) is None:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    # 在发出 HTTP 200 的 SSE 响应头之前，先校验显式指定的技能和 MCP 命令。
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
    """将耗时的对话、规划或目标任务提交到 PostgreSQL 队列。"""
    return await enqueue_agent_task(runtime, user, body)


@router.get("/tasks", response_model=list[VectorAgentTaskSummary])
async def list_tasks(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorAgentTaskSummary]:
    """列出当前账户的 Agent 后台任务。"""
    return await list_agent_tasks(runtime, user, limit=limit)


@router.get("/tasks/{task_id}", response_model=VectorAgentTaskDetail)
async def get_task(task_id: UUID, user: User, runtime: Runtime) -> VectorAgentTaskDetail:
    """返回单个已授权后台任务的状态和已保存结果。"""
    return await get_agent_task(runtime, user, task_id)


@router.delete("/tasks/{task_id}")
async def cancel_task(task_id: UUID, user: User, runtime: Runtime) -> dict:
    """取消当前账户待处理或正在执行的后台任务。"""
    return await cancel_agent_task(runtime, user, task_id)


@router.get("/workspace/tree")
async def workspace_tree(
    user: User,
    runtime: Runtime,
    scope: Literal["all", "knowledge", "artifacts"] = Query(default="all"),
    prefix: str = Query(default="", max_length=300),
) -> dict:
    """返回知识文件和产物的目录树。"""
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
    """预览知识文件或产物的指定行范围。"""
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
    """在当前账户的产物目录中写入 UTF-8 文件。"""
    return write_workspace_artifact(runtime, user, path=body.path, content=body.content)


@router.delete("/workspace/file")
async def workspace_delete_file(
    user: User,
    runtime: Runtime,
    path: str = Query(min_length=1, max_length=400),
) -> dict:
    """从当前账户的产物目录删除文件。"""
    return delete_workspace_artifact(runtime, user, path=path)


@router.get("/sessions", response_model=list[VectorAgentSessionSummary])
async def list_agent_sessions(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
    page: int = Query(default=1, ge=1, le=1000),
) -> list[VectorAgentSessionSummary]:
    """列出当前账户已保存的 Agent 会话。"""
    return await runtime.agent.list_sessions(user, limit=limit, page=page)


@router.get("/sessions/{session_id}", response_model=VectorAgentSessionDetail)
async def get_agent_session(
    session_id: str, user: User, runtime: Runtime
) -> VectorAgentSessionDetail:
    """返回当前账户单个会话的消息和元数据。"""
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
    """按指定运行 ID 或运行序号创建会话分支。"""
    return await runtime.agent.branch_session(user, session_id, body)


@router.get("/sessions/{session_id}/branches", response_model=list[VectorAgentSessionSummary])
async def list_agent_session_branches(
    session_id: str,
    user: User,
    runtime: Runtime,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[VectorAgentSessionSummary]:
    """列出当前账户指定会话的直接分支。"""
    return await runtime.agent.list_branches(user, session_id, limit=limit, offset=offset)


@router.patch("/sessions/{session_id}", response_model=VectorAgentSessionSummary)
async def update_agent_session(
    session_id: str, body: VectorSessionPatch, user: User, runtime: Runtime
) -> VectorAgentSessionSummary:
    """更新自己的会话，其他账户和不存在的会话均返回 404。"""
    return await runtime.agent.update_session(user, session_id, body)


@router.delete("/sessions/{session_id}")
async def delete_agent_session(session_id: str, user: User, runtime: Runtime) -> dict:
    """删除当前账户的一个 Agent 会话。"""
    return await runtime.agent.delete_session(user, session_id)


@router.get("/memories", response_model=list[VectorAgentMemoryItem])
async def list_agent_memories(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorAgentMemoryItem]:
    """列出当前账户保存在 PostgreSQL 的跨会话记忆。"""
    return await runtime.agent.list_memories(user, limit=limit)


@router.post("/memories", response_model=VectorAgentMemoryItem, status_code=201)
async def create_agent_memory(
    body: VectorAgentMemoryInput, user: User, runtime: Runtime
) -> VectorAgentMemoryItem:
    """手动添加一条长期记忆并保存。"""
    return await runtime.agent.upsert_memory(user, body)


@router.delete("/memories/{memory_id}")
async def delete_agent_memory(memory_id: str, user: User, runtime: Runtime) -> dict:
    """删除当前账户的一条长期记忆。"""
    return await runtime.agent.delete_memory(user, memory_id)
