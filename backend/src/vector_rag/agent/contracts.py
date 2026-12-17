"""定义 Agent 对话、会话、记忆、计划、工作区和任务的数据结构。"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input
from ..rag.contracts import (
    DEFAULT_TOP_K,
    DEFAULT_USE_RERANK,
    VectorCitation,
    VectorEvidence,
    VectorSearchFilters,
    VectorTokenUsage,
)

VectorAgentMode = Literal["auto", "rag_first", "sql_first", "plan", "goal"]
VectorPermissionMode = Literal["ask_every", "default", "auto", "full_auto"]
VectorAgentStatus = Literal["succeeded", "partial", "planned", "awaiting_approval", "failed"]
VectorSubagentRole = Literal["knowledge_researcher", "data_analyst", "report_writer"]


class VectorPlanStep(BaseModel):
    """规划模式生成或目标模式跟踪的一条结构化步骤。"""

    step_id: str
    title: str
    tool_hint: str = "auto"
    status: Literal["pending", "in_progress", "done", "skipped"] = "pending"


class VectorAgentChatRequest(Input):
    """同步、流式或后台 Agent 回合的请求。可指定执行模式。"""

    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    mode: VectorAgentMode = "auto"
    permission_mode: VectorPermissionMode = "full_auto"
    top_k: int = Field(default=DEFAULT_TOP_K, ge=1, le=20)
    use_rerank: bool = DEFAULT_USE_RERANK
    rewrite_query: bool = False
    strict_citations: bool = True
    stream_draft: bool = Field(
        default=False, description="接收待核验草稿，客户端须标明状态并以 final 替换，失败时清除。"
    )
    stream_plain_text: bool = Field(
        default=False, description="普通聊天实时输出，涉及检索证据的回复仍按引用策略核验。"
    )
    project_id: str | None = Field(
        default=None, pattern=r"^[a-f0-9]{24}$", description="聊天项目归档标识，不授予资源访问权。"
    )
    enable_memory: bool = True
    async_memory: bool = True
    enable_guardrails: bool = True
    execute_plan: bool = False
    max_goal_iterations: int = Field(default=3, ge=1, le=5)
    enable_subagents: bool = True
    enable_mcp: bool = False
    target_subagent: VectorSubagentRole | None = None
    selected_db_connection_ids: list[UUID] = Field(default_factory=list, max_length=10)
    selected_source_ids: list[UUID] = Field(default_factory=list, max_length=20)
    selected_skills: list[str] = Field(default_factory=list, max_length=10)
    selected_mcp_servers: list[str] = Field(default_factory=list, max_length=10)
    filters: VectorSearchFilters | None = None

    @model_validator(mode="after")
    def validate_message(self):
        if not self.message.strip():
            raise ValueError("Message must not be blank")
        return self


class VectorAgentToolStep(BaseModel):
    """经脱敏处理的单次工具或子智能体调用记录。"""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["succeeded", "blocked", "failed"]
    duration_ms: int = 0
    summary: str = ""


class VectorSQLReceipt(BaseModel):
    """Agent 回合产生的只读 SQL 查询凭证，可用于核对回答引用。"""

    ref_id: str
    connection_id: UUID
    columns: list[str]
    row_count: int
    duration_ms: int


class VectorPendingApproval(BaseModel):
    """执行工具前暂停，等待用户确认的运行请求。"""

    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk_level: Literal["read_internal", "read_external", "write_or_delegate"] = "write_or_delegate"
    pause_type: str = "confirmation"
    requires_confirmation: bool = True


class VectorApprovalDecision(Input):
    """用户对单个待审批工具调用的允许或拒绝决定。"""

    tool_call_id: str = Field(min_length=1, max_length=200)
    approved: bool
    note: str | None = Field(default=None, max_length=1000)


class VectorAgentContinueRequest(Input):
    """提交工具审批决定并恢复暂停的运行。"""

    session_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
    )
    permission_mode: VectorPermissionMode | None = None
    decisions: list[VectorApprovalDecision] = Field(min_length=1, max_length=20)
    strict_citations: bool = True
    enable_memory: bool = True
    async_memory: bool = True
    enable_subagents: bool = True
    enable_mcp: bool | None = None


class VectorPermissionModeSpec(BaseModel):
    """前端展示一档工具权限策略所需的信息。"""

    mode: VectorPermissionMode
    label: str
    label_en: str
    description: str
    default_for_ui: bool = False
    requires_confirmation_risks: list[str] = Field(default_factory=list)


class VectorAgentPermissionsResponse(BaseModel):
    """工具权限分档、审批类型、风险分级和固定限制。"""

    modes: list[VectorPermissionModeSpec]
    agno_approval_types: list[str]
    agno_pause_types: list[str]
    tool_risks: dict[str, str]
    guardrails_enabled: bool
    guardrails: list[str]
    hard_locked_boundaries: list[str]


class VectorResolvedInvocations(BaseModel):
    """本轮生效的资源引用和命令，包含子智能体、数据库、知识库、技能和 MCP。"""

    target_subagent: VectorSubagentRole | None = None
    selected_db_connection_ids: list[UUID] = Field(default_factory=list)
    selected_source_ids: list[UUID] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)
    selected_mcp_servers: list[str] = Field(default_factory=list)


class VectorMentionItem(BaseModel):
    """输入 @ 时可选择的一条子智能体、数据库或知识库记录。"""

    id: str
    kind: Literal["subagent", "database", "knowledge_base"]
    trigger: Literal["@"] = "@"
    syntax: str
    label: str
    description: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class VectorCommandItem(BaseModel):
    """输入 / 时可选择的一条技能或 MCP 命令。"""

    id: str
    kind: Literal["skill", "mcp"]
    trigger: Literal["/"] = "/"
    syntax: str
    label: str
    description: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class VectorAgentInvocationsResponse(BaseModel):
    """按账户隔离的统一资源和命令目录。"""

    mentions: dict[str, list[VectorMentionItem]]
    commands: dict[str, list[VectorCommandItem]]


class VectorAgentChatResponse(BaseModel):
    """Agent 回合结果，包含工具步骤、计划、审批、引用和用量。"""

    status: VectorAgentStatus
    session_id: str
    run_id: str | None = None
    mode: VectorAgentMode
    permission_mode: VectorPermissionMode = "full_auto"
    invocations: VectorResolvedInvocations | None = None
    answer: str
    citations: list[VectorCitation] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    sql_citations: list[str] = Field(default_factory=list)
    evidences: list[VectorEvidence] = Field(default_factory=list)
    sql_receipts: list[VectorSQLReceipt] = Field(default_factory=list)
    steps: list[VectorAgentToolStep] = Field(default_factory=list)
    plan: list[VectorPlanStep] = Field(default_factory=list)
    pending_approvals: list[VectorPendingApproval] = Field(default_factory=list)
    iterations: int = 1
    artifacts_written: list[str] = Field(default_factory=list)
    memory_job_id: UUID | None = None
    usage: VectorTokenUsage = Field(default_factory=VectorTokenUsage)
    warnings: list[str] = Field(default_factory=list)


class VectorSessionPatch(Input):
    """仅更新显式提供的标题和侧栏状态。"""

    title: str | None = Field(default=None, min_length=1, max_length=100)
    pinned: bool | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def require_changes(self) -> "VectorSessionPatch":
        if not self.model_dump(exclude_none=True):
            raise ValueError("No session changes supplied")
        return self


class VectorAgentSessionSummary(BaseModel):
    """PostgreSQL 中仅当前所有者可读的会话摘要。"""

    session_id: str
    project_id: str | None = None
    pinned: bool = False
    archived: bool = False
    title: str | None = None
    parent_session_id: str | None = None
    branched_from_run_id: str | None = None
    branched_from_run_index: int | None = None
    created_at: int | None = None
    updated_at: int | None = None
    run_count: int = 0


class VectorAgentSessionMessage(BaseModel):
    """从已保存会话提取并统一格式的用户或助手消息。"""

    role: str
    content: str
    run_id: str | None = None
    run_index: int | None = None
    created_at: int | None = None
    status: str | None = None
    pending_approvals: list[VectorPendingApproval] = Field(default_factory=list)
    evidences: list[VectorEvidence] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)


class VectorAgentSessionDetail(VectorAgentSessionSummary):
    """会话详情，包含已保存消息和当前待审批项。"""

    messages: list[VectorAgentSessionMessage] = Field(default_factory=list)
    pending_run_id: str | None = None
    pending_approvals: list[VectorPendingApproval] = Field(default_factory=list)


class VectorAgentBranchRequest(Input):
    """按运行 ID 或从零开始的运行序号分支出新会话。"""

    from_run_id: str | None = Field(default=None, max_length=128)
    from_run_index: int | None = Field(default=None, ge=0, le=500)
    title: str | None = Field(default=None, max_length=200)


class VectorAgentMemoryInput(Input):
    """创建或更新用户的长期记忆。"""

    memory: str = Field(min_length=1, max_length=2000)
    topics: list[str] = Field(default_factory=list, max_length=10)


class VectorAgentMemoryItem(BaseModel):
    """保存在 PostgreSQL 内、可跨会话使用的用户记忆。"""

    memory_id: str
    memory: str
    topics: list[str] = Field(default_factory=list)
    updated_at: int | None = None


class VectorAgentTaskSummary(BaseModel):
    """PostgreSQL processing_jobs 中的 Agent 后台任务状态。"""

    task_id: UUID
    status: str
    mode: str = "auto"
    message: str = ""
    attempts: int = 0
    error_code: str | None = None
    created_at: datetime | None = None
    finished_at: datetime | None = None


class VectorAgentTaskDetail(VectorAgentTaskSummary):
    """单个后台任务的状态和已保存的执行结果。"""

    result: dict[str, Any] | None = None


class VectorWorkspaceFileWriteRequest(Input):
    """在当前账户的产物目录中创建或覆盖 UTF-8 文件。"""

    path: str = Field(min_length=1, max_length=400)
    content: str = Field(max_length=512 * 1024)


class VectorAgentSkillItem(BaseModel):
    """一项已加载 Skill 的公开信息。具体指令按需加载。"""

    name: str
    description: str
    scripts: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)


class VectorMCPServerSummary(BaseModel):
    """外部 MCP 服务摘要，省略凭据等敏感配置。"""

    name: str
    transport: str
    endpoint: str


class VectorAgentCapabilitiesResponse(BaseModel):
    """Agent 运行能力的公开摘要，省略敏感配置。"""

    engine: str = "Vector Agent"
    agno_version: str
    db_schema: str
    llm_enabled: bool
    llm_model: str | None = None
    memory_enabled: bool = True
    async_memory_queue: bool = True
    task_queue: bool = True
    workspace_enabled: bool = True
    web_fetch_enabled: bool = True
    guardrails_enabled: bool = True
    modes: list[VectorAgentMode]
    permission_modes: list[VectorPermissionMode] = Field(
        default_factory=lambda: ["ask_every", "default", "auto", "full_auto"]
    )
    tools: list[str]
    subagents: list[str] = Field(default_factory=list)
    skills: list[VectorAgentSkillItem] = Field(default_factory=list)
    mcp_servers: list[VectorMCPServerSummary] = Field(default_factory=list)
