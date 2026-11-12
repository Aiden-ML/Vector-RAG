"""Agno-native 4-tier permission policies, HITL tool confirmation, and guardrails for Vector Agent."""

from typing import Any, Literal

from agno.approval.types import ApprovalType
from agno.guardrails import PIIDetectionGuardrail, PromptInjectionGuardrail
from agno.tools.function import Function

from ..core.config import Settings

VectorPermissionMode = Literal["ask_every", "default", "auto", "full_auto"]
ToolRiskLevel = Literal["read_internal", "read_external", "write_or_delegate"]

TOOL_RISK_LEVELS: dict[str, ToolRiskLevel] = {
    "vector_search_knowledge": "read_internal",
    "vector_list_db_connections": "read_internal",
    "vector_get_db_schema": "read_internal",
    "vector_list_workspace_files": "read_internal",
    "vector_read_workspace_file": "read_internal",
    "vector_query_database": "read_external",
    "vector_fetch_webpage": "read_external",
    "vector_write_workspace_file": "write_or_delegate",
    "vector_delegate_subagent": "write_or_delegate",
}

PERMISSION_MODE_SPECS: list[dict[str, Any]] = [
    {
        "mode": "ask_every",
        "label": "请求审核",
        "label_en": "Ask Every Time",
        "description": "每条工具命令执行前都需要用户批准。",
        "default_for_ui": False,
        "requires_confirmation_risks": ["read_internal", "read_external", "write_or_delegate"],
    },
    {
        "mode": "default",
        "label": "默认",
        "label_en": "Default",
        "description": "内部只读检索自动放行；外库查询、网页抓取、写文件、子智能体与 MCP 等敏感操作前征求同意。",
        "default_for_ui": False,
        "requires_confirmation_risks": ["read_external", "write_or_delegate"],
    },
    {
        "mode": "auto",
        "label": "自动",
        "label_en": "Auto",
        "description": "自动决定是否运行命令：内部只读与安全只读外部查询自动放行，仅写文件、委派子智能体与写类 MCP 需批准。",
        "default_for_ui": True,
        "requires_confirmation_risks": ["write_or_delegate"],
    },
    {
        "mode": "full_auto",
        "label": "全自动模式",
        "label_en": "Full Auto",
        "description": "在底层不可绕过的安全护栏（SQL 只读、沙箱防穿越、SSRF、多租户隔离）内，所有已授权命令直接运行。",
        "default_for_ui": False,
        "requires_confirmation_risks": [],
    },
]

HARD_LOCKED_BOUNDARIES: list[str] = [
    "SQLGlot AST read-only SQL gateway (allowlisted tables, SELECT only, 5s timeout, max 200 rows)",
    "Server-bound user_id multi-tenant isolation across Data, RAG, Agent, Eval, and Telemetry",
    "Workspace sandbox (knowledge/ read-only; artifacts/ relative path traversal blocked; no host shell)",
    "Web fetch SSRF protection (loopback, cloud metadata 169.254.169.254, private CIDRs blocked)",
    "Per-turn model iteration budget and wall-clock timeout cap",
    "Production HS256 JWT enforcement, Fernet encrypted DSNs, and PEM private key redaction",
]


def tool_risk_level(tool_name: str) -> ToolRiskLevel:
    """Classify a tool by risk level; unknown / external MCP tools default to write_or_delegate."""
    return TOOL_RISK_LEVELS.get(tool_name, "write_or_delegate")


def requires_tool_confirmation(tool_name: str, permission_mode: VectorPermissionMode) -> bool:
    """Determine whether Agno should pause for HITL confirmation before running this tool."""
    if permission_mode == "full_auto":
        return False
    if permission_mode == "ask_every":
        return True
    risk = tool_risk_level(tool_name)
    if permission_mode == "default":
        return risk in {"read_external", "write_or_delegate"}
    # permission_mode == "auto"
    return risk == "write_or_delegate"


def apply_permission_policy(tools: list[Any], permission_mode: VectorPermissionMode) -> list[Any]:
    """Wrap Vector callables as Agno Function objects with native requires_confirmation/approval_type."""
    wrapped: list[Any] = []
    for item in tools:
        if callable(item) and not isinstance(item, Function):
            fn_tool = Function.from_callable(item)
            needs_confirm = requires_tool_confirmation(fn_tool.name, permission_mode)
            fn_tool.requires_confirmation = needs_confirm
            fn_tool.approval_type = (
                ApprovalType.required.value if needs_confirm else ApprovalType.audit.value
            )
            wrapped.append(fn_tool)
        elif isinstance(item, Function):
            needs_confirm = requires_tool_confirmation(item.name, permission_mode)
            item.requires_confirmation = needs_confirm
            item.approval_type = (
                ApprovalType.required.value if needs_confirm else ApprovalType.audit.value
            )
            wrapped.append(item)
        else:
            # Toolkit / MCPTools instances: propagate native requires_confirmation to every exposed Function
            for attr in ("functions", "async_functions"):
                fn_map = getattr(item, attr, None)
                if isinstance(fn_map, dict):
                    for fn_obj in fn_map.values():
                        if isinstance(fn_obj, Function):
                            needs_confirm = requires_tool_confirmation(fn_obj.name, permission_mode)
                            fn_obj.requires_confirmation = needs_confirm
                            fn_obj.approval_type = (
                                ApprovalType.required.value
                                if needs_confirm
                                else ApprovalType.audit.value
                            )
            wrapped.append(item)
    return wrapped


def build_agent_guardrails(settings: Settings, *, enabled: bool = True) -> list[Any]:
    """Construct Agno native input guardrails (PromptInjection + PII masking)."""
    if not (settings.agent_guardrails_enabled and enabled):
        return []
    return [
        PromptInjectionGuardrail(),
        PIIDetectionGuardrail(mask_pii=True),
    ]
