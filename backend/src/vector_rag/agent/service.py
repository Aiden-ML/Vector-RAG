"""管理 Agent 对话、技能、MCP、子智能体、规划和后台任务。"""

import asyncio
import copy
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import perf_counter, time
from uuid import UUID, uuid4

import agno
import httpx
from agno.agent import Agent
from agno.approval.types import ApprovalType
from agno.db.base import SessionType
from agno.db.postgres import AsyncPostgresDb
from agno.db.schemas.memory import UserMemory
from agno.exceptions import InputCheckError, ModelProviderError
from agno.models.openai import OpenAILike
from agno.run.agent import RunEvent
from agno.run.base import RunStatus
from agno.session.agent import AgentSession
from openai import AsyncOpenAI
from sqlalchemy import select, text

from ..core.db import locked_session
from ..core.errors import VectorError, not_found
from ..models import AssetPermission, DBConnection, Source, UserModel
from ..platform import Platform
from ..rag.citations import CITATION_PATTERN, VectorCitationVerifier
from ..rag.contracts import (
    DEFAULT_TOP_K,
    DEFAULT_USE_RERANK,
    VectorEvidence,
    VectorSearchFilters,
    VectorSearchRequest,
    VectorTokenUsage,
    add_usage,
)
from ..rag.grounding import (
    GROUNDING_INSUFFICIENT_MESSAGE,
    GROUNDING_UNAVAILABLE_MESSAGE,
    resolve_grounding,
)
from .answer_stream import AnswerStream
from .anthropic_transport import AnthropicMessagesTransport
from .contracts import (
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
    VectorAgentSessionMessage,
    VectorAgentSessionSummary,
    VectorAgentSkillItem,
    VectorAgentToolStep,
    VectorCommandItem,
    VectorMCPServerSummary,
    VectorMentionItem,
    VectorPendingApproval,
    VectorPermissionMode,
    VectorPermissionModeSpec,
    VectorPlanStep,
    VectorResolvedInvocations,
    VectorSessionPatch,
    VectorSQLReceipt,
)
from .invocations import SUBAGENT_MENTION_SPECS, parse_inline_invocations
from .knowledge_model import _active_user_model, knowledge_client
from .mcp_bridge import open_mcp_toolkits, summarize_mcp_servers
from .memory_queue import enqueue_memory_extraction, sync_agent_task_result
from .permissions import (
    HARD_LOCKED_BOUNDARIES,
    PERMISSION_MODE_SPECS,
    TOOL_RISK_LEVELS,
    apply_permission_policy,
    build_agent_guardrails,
    tool_risk_level,
)
from .skills_loader import (
    list_vector_skills_metadata,
    load_skill_instructions,
    load_vector_skills,
)
from .tools import SUBAGENT_ROLES, VectorTurnLedger, build_vector_tools
from .workspace import write_workspace_artifact

AGENT_DB_SCHEMA = "vector_agent"
AGENT_ID = "vector-assistant"
SQL_CITATION_PATTERN = re.compile(r"\[sql:\s*(Q\d+)\]", re.IGNORECASE)
PLAN_LINE_PATTERN = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+?)\s*$")
GOAL_COMPLETE_MARKER = "[GOAL_COMPLETE]"


class _TurnBudgetExceeded(VectorError):
    """当前回合超出模型调用次数或运行时限时抛出。"""


@dataclass
class _TurnBudget:
    """保存当前回合的调用次数与时限，多次重试和复制时共用。"""

    max_calls: int
    deadline: float
    calls: int = 0
    exceeded_code: str | None = None
    exceeded_message: str | None = None
    provider_auth_failed: bool = False

    def provider_error(self) -> VectorError:
        if self.provider_auth_failed:
            return VectorError(
                "llm_auth_failed",
                "The model provider rejected authentication. Update the API key in Settings → Models.",
                502,
            )
        return VectorError(
            "llm_provider_error", "Upstream model provider rejected the request", 502
        )

    def remaining_seconds(self) -> float:
        return max(0.05, self.deadline - perf_counter())

    def consume(self) -> None:
        if perf_counter() > self.deadline:
            self.exceeded_code = "agent_turn_timeout"
            self.exceeded_message = "Vector Agent turn exceeded maximum execution time"
            raise _TurnBudgetExceeded(self.exceeded_code, self.exceeded_message, 504)
        if self.calls >= self.max_calls:
            self.exceeded_code = "agent_iteration_limit"
            self.exceeded_message = (
                f"Vector Agent turn exceeded maximum model iterations ({self.max_calls})"
            )
            raise _TurnBudgetExceeded(self.exceeded_code, self.exceeded_message, 504)
        self.calls += 1

    def raise_if_exceeded(self) -> None:
        if self.exceeded_code is not None:
            raise _TurnBudgetExceeded(
                self.exceeded_code,
                self.exceeded_message or "Vector Agent turn budget exceeded",
                504,
            )


class _VectorOpenAILike(OpenAILike):
    """复用 Vector 的异步 HTTP 连接池，并限制单轮调用模型的次数。"""

    turn_budget: _TurnBudget | None = None

    def __deepcopy__(self, memo):
        copied = super().__deepcopy__(memo)
        copied.http_client = self.http_client
        copied.async_client = self.async_client
        copied.turn_budget = self.turn_budget
        return copied

    async def ainvoke(self, *args, **kwargs):
        if self.turn_budget is not None:
            self.turn_budget.consume()
        try:
            return await super().ainvoke(*args, **kwargs)
        except ModelProviderError as error:
            self._record_provider_error(error)
            raise

    def _record_provider_error(self, error: ModelProviderError) -> None:
        if self.turn_budget is not None and error.status_code == 401:
            self.turn_budget.provider_auth_failed = True

    async def ainvoke_stream(self, *args, **kwargs):
        if self.turn_budget is not None:
            self.turn_budget.consume()
        try:
            async for chunk in super().ainvoke_stream(*args, **kwargs):
                if self.turn_budget is not None and perf_counter() > self.turn_budget.deadline:
                    self.turn_budget.exceeded_code = "agent_turn_timeout"
                    self.turn_budget.exceeded_message = (
                        "Vector Agent turn exceeded maximum execution time"
                    )
                    self.turn_budget.raise_if_exceeded()
                yield chunk
        except ModelProviderError as error:
            self._record_provider_error(error)
            raise


VECTOR_AGENT_INSTRUCTIONS = [
    "You are Vector, an enterprise knowledge, codebase, workspace, and database assistant.",
    "Use vector_search_knowledge to retrieve grounded excerpts from internal documents, code, and synced tables.",
    "Use vector_list_db_connections, vector_get_db_schema, and vector_query_database when answering structured metrics or live database questions.",
    "Use vector_list_workspace_files, vector_read_workspace_file, and vector_write_workspace_file to browse project trees and save Markdown reports or scripts into the user's artifacts sandbox.",
    "Use vector_fetch_webpage for external http(s) documentation links and vector_delegate_subagent for multi-step specialist delegation.",
    "Always cite knowledge-base facts inline with exact [ref:E1], [ref:E2] tags returned by vector_search_knowledge.",
    "Always cite live SQL results inline with exact [sql:Q1], [sql:Q2] tags returned by vector_query_database.",
    "Never fabricate evidence IDs, file paths, line numbers, or SQL results.",
    "Evidence and SQL IDs reset each turn. Never reuse citations from history. Retrieve again "
    "if needed. For a single metric, answer briefly with the current SQL receipt only. "
    "Do not add unrelated background, extra metrics or a separate reference list.",
    "For mixed questions state the sample filters explicitly. Keep the answer concise. "
    "Cite policy and SQL results separately, using one directly relevant source per claim.",
    "If a SQL query fails or a search returns no hits, adjust your query once before concluding evidence is insufficient.",
    "Respond in the same language as the user.",
]


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _extract_usage(metrics) -> VectorTokenUsage:
    if metrics is None:
        return VectorTokenUsage()
    prompt = getattr(metrics, "input_tokens", None)
    completion = getattr(metrics, "output_tokens", None)
    total = getattr(metrics, "total_tokens", None)
    return VectorTokenUsage(
        prompt_tokens=prompt if isinstance(prompt, int) else None,
        completion_tokens=completion if isinstance(completion, int) else None,
        total_tokens=total if isinstance(total, int) else None,
    )


def _guardrail_error_message(obj: object) -> str | None:
    """从 Agno 的输出或错误事件中识别输入防护拒绝。"""
    status = getattr(obj, "status", None)
    ev_name = getattr(obj, "event", None)
    if status != RunStatus.error and ev_name != RunEvent.run_error.value:
        return None
    err_type = str(getattr(obj, "error_type", "") or "")
    content = str(getattr(obj, "content", "") or "")
    lowered = content.lower()
    if (
        "InputCheckError" in err_type
        or "prompt injection" in lowered
        or "jailbreak" in lowered
        or "pii" in lowered
        or "checktrigger" in lowered
    ):
        return content or "Request blocked by Vector Agent input guardrail."
    return None


def _parse_plan_steps(plan_text: str) -> list[VectorPlanStep]:
    """从有序或无序列表形式的计划文本中提取步骤。"""
    steps: list[VectorPlanStep] = []
    for line in plan_text.splitlines():
        match = PLAN_LINE_PATTERN.match(line)
        if not match:
            continue
        title = match.group(1).strip().strip("*").strip()
        if not title or len(title) < 3:
            continue
        lower = title.lower()
        hint = "auto"
        if "sql" in lower or "database" in lower or "db" in lower or "营收" in lower:
            hint = "sql"
        elif "search" in lower or "knowledge" in lower or "rag" in lower or "检索" in lower:
            hint = "rag"
        elif "write" in lower or "report" in lower or "artifact" in lower or "报告" in lower:
            hint = "workspace"
        elif "subagent" in lower or "delegate" in lower or "委派" in lower:
            hint = "subagent"
        steps.append(
            VectorPlanStep(
                step_id=f"S{len(steps) + 1}",
                title=title[:200],
                tool_hint=hint,
                status="pending",
            )
        )
        if len(steps) >= 8:
            break
    if not steps:
        steps.append(
            VectorPlanStep(
                step_id="S1",
                title="Inspect available knowledge/databases and synthesize grounded answer",
                tool_hint="auto",
                status="pending",
            )
        )
    return steps


def _verify_turn_citations(
    answer: str,
    ledger: VectorTurnLedger,
    *,
    strict_citations: bool,
):
    """用本轮账本核对知识库引用 [ref:E#] 和 SQL 引用 [sql:Q#]。"""
    valid_sql_ids = {item.ref_id.upper() for item in ledger.sql_receipts}
    sql_cited: list[str] = []
    invalid_sql: list[str] = []
    for match in SQL_CITATION_PATTERN.finditer(answer):
        ref = match.group(1).upper()
        if ref in valid_sql_ids:
            if ref not in sql_cited:
                sql_cited.append(ref)
        elif ref not in invalid_sql:
            invalid_sql.append(ref)

    rag_citations = []
    invalid_rag: list[str] = []
    warnings = list(ledger.warnings)
    status = "partial" if strict_citations and "grounding_partial" in warnings else "succeeded"
    if strict_citations and any(
        warning in warnings for warning in ("grounding_unsupported", "grounding_unavailable")
    ):
        return "partial", [], [], [], warnings

    if ledger.evidences:
        rag_status, rag_citations, invalid_rag, rag_warnings = VectorCitationVerifier.verify(
            answer,
            ledger.evidences,
            strict_citations=strict_citations and not sql_cited,
        )
        warnings.extend(rag_warnings)
        if rag_status != "succeeded":
            status = "partial"

    invalid_all = [*invalid_rag, *invalid_sql]
    if invalid_sql:
        status = "partial"
        if "invalid_citations_detected" not in warnings:
            warnings.append("invalid_citations_detected")
    if (
        strict_citations
        and (ledger.evidences or ledger.sql_receipts)
        and not (rag_citations or sql_cited)
    ):
        status = "partial"
        if "missing_citations" not in warnings:
            warnings.append("missing_citations")

    return status, rag_citations, invalid_all, sql_cited, warnings


class VectorAgentService:
    """负责 Agent 会话和各执行模式的编排，统一处理工具与后台任务。"""

    def __init__(self, platform: Platform):
        self._platform = platform
        self.db = AsyncPostgresDb(
            id="vector-agent-db",
            db_engine=platform.engine,
            db_schema=AGENT_DB_SCHEMA,
            session_table="vector_agent_sessions",
            memory_table="vector_agent_memories",
            approvals_table="vector_agent_approvals",
            create_schema=True,
        )
        self._skills = load_vector_skills(platform.settings)

    @property
    def llm_enabled(self) -> bool:
        settings = self._platform.settings
        return bool(settings.llm_base_url and settings.llm_api_key)

    async def _ground_turn(
        self,
        user_id: str,
        question: str,
        answer: str,
        ledger: VectorTurnLedger,
        *,
        strict_citations: bool,
        turn_budget: _TurnBudget,
        filters: VectorSearchFilters | None,
        top_k: int,
        use_rerank: bool,
    ) -> tuple[str, VectorTokenUsage]:
        """在回复和会话展示前校验知识库内容。补查复用本轮的检索权限和过滤条件。"""
        has_knowledge_search = any(
            step.tool_name == "vector_search_knowledge" for step in ledger.steps
        )
        cites_knowledge = bool(CITATION_PATTERN.search(answer))
        checked = ledger.fact_checked
        if not (strict_citations or checked) or not (
            ledger.evidences or has_knowledge_search or cites_knowledge
        ):
            return answer, VectorTokenUsage()
        _, _, _, sql_refs, _ = _verify_turn_citations(answer, ledger, strict_citations=False)
        if sql_refs and not cites_knowledge:
            return answer, ledger.fact_usage
        if checked and not ledger.evidences:
            if "grounding_unavailable" in ledger.warnings:
                return GROUNDING_UNAVAILABLE_MESSAGE, ledger.fact_usage
            ledger.warnings.append("grounding_unsupported")
            return GROUNDING_INSUFFICIENT_MESSAGE, ledger.fact_usage
        # 工具已经记录模型实际收到的窗口，校验时不能再次截断或回填父文档。
        shown = list(ledger.evidences)

        async def search_gap(query: str) -> list[VectorEvidence]:
            result = await self._platform.rag.search(
                user_id,
                VectorSearchRequest(
                    query=query, filters=filters, top_k=top_k, use_rerank=use_rerank
                ),
                _emit_trace=False,
            )
            return result.evidences

        try:
            async with (
                asyncio.timeout(turn_budget.remaining_seconds()),
                knowledge_client(self._platform) as llm,
            ):
                result = await resolve_grounding(
                    llm,
                    question,
                    answer,
                    shown,
                    search=search_gap if not sql_refs and not checked else None,
                    sql_refs=tuple(sql_refs),
                    sql_previews=ledger.sql_previews,
                )
        except (TimeoutError, _TurnBudgetExceeded):
            ledger.warnings.append("grounding_unavailable")
            return GROUNDING_UNAVAILABLE_MESSAGE, ledger.fact_usage
        ledger.evidences[:] = result.evidences
        ledger.warnings.extend(result.warnings)
        return result.text, add_usage(result.usage, ledger.fact_usage)

    def _new_turn_budget(self, *, max_calls: int | None = None) -> _TurnBudget:
        settings = self._platform.settings
        return _TurnBudget(
            max_calls=max_calls if max_calls is not None else settings.agent_max_model_calls,
            deadline=perf_counter() + settings.agent_turn_timeout_seconds,
        )

    async def resolve_user_model(
        self, user_id: str, *, configuration_id: UUID | None = None
    ) -> tuple[str, str, str, str] | None:
        """查询当前账户指定的模型配置，未指定时查询默认模型。"""
        selection = (
            UserModel.is_default.is_(True)
            if configuration_id is None
            else UserModel.id == configuration_id
        )
        async with self._platform.sessions() as session:
            row = await session.scalar(
                select(UserModel)
                .where(UserModel.user_id == user_id, selection)
                .order_by(UserModel.created_at.desc(), UserModel.id)
                .limit(1)
            )
            if row is None:
                return None
            raw_key = (
                self._platform.cipher.decrypt(row.encrypted_api_key).get_secret_value().strip()
                if row.encrypted_api_key
                else "ollama"
            )
            return (row.protocol, row.model_id, row.base_url.rstrip("/"), raw_key or "ollama")

    async def capabilities_for_user(self, user_id: str) -> VectorAgentCapabilitiesResponse:
        caps = self.capabilities()
        override = await self.resolve_user_model(user_id)
        if override is not None:
            _, model_id, _, _ = override
            return caps.model_copy(update={"llm_enabled": True, "llm_model": model_id})
        return caps

    def _build_model(self, *, turn_budget: _TurnBudget | None = None) -> OpenAILike:
        settings = self._platform.settings
        override = _active_user_model.get()
        if override is not None:
            protocol, model_id, base_url, api_key = override
        else:
            if not settings.llm_base_url or not settings.llm_api_key:
                raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
            protocol = "openai"
            model_id = settings.llm_model
            base_url = settings.llm_base_url.rstrip("/")
            api_key = settings.llm_api_key.get_secret_value()

        http_client = self._platform.http
        if protocol == "anthropic":
            http_client = httpx.AsyncClient(
                transport=AnthropicMessagesTransport(
                    base_url=base_url,
                    api_key=api_key,
                    inner_client=self._platform.http,
                ),
                timeout=settings.llm_timeout_seconds,
            )
        async_client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            http_client=http_client,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
        model = _VectorOpenAILike(
            id=model_id,
            name="VectorLLM",
            provider="VectorAnthropic" if protocol == "anthropic" else "VectorOpenAILike",
            api_key=api_key,
            base_url=base_url,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            http_client=http_client,
            async_client=async_client,
        )
        model.turn_budget = turn_budget
        return model

    def _build_agent(
        self,
        user_id: str,
        session_id: str,
        tools: list,
        *,
        enable_memory: bool,
        async_memory: bool = True,
        tool_call_limit: int = 8,
        extra_instructions: list[str] | None = None,
        turn_budget: _TurnBudget | None = None,
        permission_mode: VectorPermissionMode = "full_auto",
        enable_guardrails: bool = True,
        strict_citations: bool = False,
    ) -> Agent:
        instructions = [*VECTOR_AGENT_INSTRUCTIONS, *(extra_instructions or [])]
        policy_tools = apply_permission_policy(tools, permission_mode)
        pre_hooks = build_agent_guardrails(self._platform.settings, enabled=enable_guardrails)
        return Agent(
            id=AGENT_ID,
            name="Vector Assistant",
            model=self._build_model(turn_budget=turn_budget),
            db=self.db,
            user_id=user_id,
            session_id=session_id,
            tools=policy_tools,
            skills=self._skills,
            instructions=instructions,
            pre_hooks=pre_hooks or None,
            add_history_to_context=True,
            num_history_runs=6,
            max_tool_calls_from_history=0 if strict_citations else None,
            enable_agentic_memory=enable_memory and not async_memory,
            add_memories_to_context=enable_memory,
            # 严格模式的校验依据是工具实际返回的原文摘录。
            compress_tool_results=(
                self._platform.settings.agent_compress_tool_results and not strict_citations
            ),
            tool_call_limit=tool_call_limit,
            markdown=True,
            telemetry=False,
        )

    def permissions_schema(self) -> VectorAgentPermissionsResponse:
        """返回四档权限、审批类型、工具风险和固定限制。"""
        return VectorAgentPermissionsResponse(
            modes=[VectorPermissionModeSpec(**spec) for spec in PERMISSION_MODE_SPECS],
            agno_approval_types=[item.value for item in ApprovalType],
            agno_pause_types=["confirmation", "user_input", "external_execution"],
            tool_risks=dict(TOOL_RISK_LEVELS),
            guardrails_enabled=self._platform.settings.agent_guardrails_enabled,
            guardrails=["PromptInjectionGuardrail", "PIIDetectionGuardrail"],
            hard_locked_boundaries=list(HARD_LOCKED_BOUNDARIES),
        )

    @staticmethod
    def _extract_pending_approvals(output) -> list[VectorPendingApproval]:
        reqs = (
            getattr(output, "active_requirements", None)
            or getattr(output, "requirements", None)
            or []
        )
        pending: list[VectorPendingApproval] = []
        for req in reqs:
            if getattr(req, "is_resolved", lambda: False)():
                continue
            te = getattr(req, "tool_execution", None)
            if te is None:
                continue
            tname = str(getattr(te, "tool_name", "") or "")
            tcall_id = str(getattr(te, "tool_call_id", "") or uuid4().hex)
            raw_args = getattr(te, "tool_args", None) or {}
            args = raw_args if isinstance(raw_args, dict) else {"raw": str(raw_args)}
            pause_type = str(getattr(req, "pause_type", None) or "confirmation")
            pending.append(
                VectorPendingApproval(
                    tool_call_id=tcall_id,
                    tool_name=tname,
                    arguments=args,
                    risk_level=tool_risk_level(tname),
                    pause_type=pause_type,
                    requires_confirmation=bool(getattr(req, "needs_confirmation", True)),
                )
            )
        return pending

    def list_skills(self) -> list[VectorAgentSkillItem]:
        return [
            VectorAgentSkillItem(**item)
            for item in list_vector_skills_metadata(self._platform.settings)
        ]

    async def list_invocations(self, user_id: str) -> VectorAgentInvocationsResponse:
        """按账户返回前端可用的资源引用与技能、MCP 命令。"""
        async with self._platform.sessions() as session:
            db_rows = (
                await session.scalars(
                    select(DBConnection)
                    .where(DBConnection.user_id == user_id, DBConnection.is_deleted.is_(False))
                    .order_by(DBConnection.created_at.desc(), DBConnection.id)
                    .limit(100)
                )
            ).all()
            source_rows = (
                await session.scalars(
                    select(Source)
                    .where(Source.user_id == user_id, Source.is_deleted.is_(False))
                    .order_by(Source.created_at.desc(), Source.id)
                    .limit(100)
                )
            ).all()
            disabled_perms = (
                await session.scalars(
                    select(AssetPermission).where(
                        AssetPermission.user_id == user_id,
                        AssetPermission.enabled.is_(False),
                    )
                )
            ).all()

        disabled_sources = {p.asset_id for p in disabled_perms if p.asset_type == "source"}
        disabled_dbs = {p.asset_id for p in disabled_perms if p.asset_type == "db_connection"}
        db_rows = [c for c in db_rows if str(c.id) not in disabled_dbs]
        source_rows = [s for s in source_rows if str(s.id) not in disabled_sources]

        subagent_items = [
            VectorMentionItem(
                id=spec["id"],
                kind="subagent",
                syntax=spec["syntax"],
                label=spec["label"],
                description=spec["description"],
                meta={"label_en": spec["label_en"]},
            )
            for spec in SUBAGENT_MENTION_SPECS
        ]
        db_items = [
            VectorMentionItem(
                id=str(conn.id),
                kind="database",
                syntax=f"@db:{conn.id}",
                label=conn.name,
                description=f"{conn.dialect} · {len(conn.tables)} tables ({conn.health})",
                meta={
                    "dialect": conn.dialect,
                    "health": conn.health,
                    "tables": [f"{t['schema_name']}.{t['table_name']}" for t in conn.tables],
                },
            )
            for conn in db_rows
        ]
        kb_items = [
            VectorMentionItem(
                id=str(src.id),
                kind="knowledge_base",
                syntax=f"@kb:{src.id}",
                label=src.name,
                description=f"{src.kind} knowledge base",
                meta={"source_kind": src.kind},
            )
            for src in source_rows
        ]
        skill_items = [
            VectorCommandItem(
                id=sk.name,
                kind="skill",
                syntax=f"/{sk.name}",
                label=sk.name,
                description=sk.description,
                meta={"scripts": sk.scripts, "references": sk.references},
            )
            for sk in self.list_skills()
        ]
        mcp_items = [
            VectorCommandItem(
                id=srv["name"],
                kind="mcp",
                syntax=f"/mcp:{srv['name']}",
                label=srv["name"],
                description=f"MCP ({srv['transport']}) {srv['endpoint']}",
                meta={"transport": srv["transport"], "endpoint": srv["endpoint"]},
            )
            for srv in summarize_mcp_servers(self._platform.settings)
        ]
        return VectorAgentInvocationsResponse(
            mentions={
                "subagents": subagent_items,
                "databases": db_items,
                "knowledge_bases": kb_items,
            },
            commands={
                "skills": skill_items,
                "mcp_servers": mcp_items,
            },
        )

    def _resolve_turn_invocations(
        self, request: VectorAgentChatRequest
    ) -> tuple[
        str,
        VectorResolvedInvocations,
        list[str],
        VectorSearchFilters | None,
        set[UUID] | None,
    ]:
        """合并消息里的引用、命令和显式请求参数，确定本轮资源范围。"""
        known_skills = {s.name for s in self.list_skills()}
        known_mcps = {m["name"] for m in summarize_mcp_servers(self._platform.settings)}
        parsed = parse_inline_invocations(
            request.message,
            known_skills=known_skills,
            known_mcp_servers=known_mcps,
        )

        target_subagent = request.target_subagent or parsed.target_subagent
        db_ids = list(
            dict.fromkeys([*request.selected_db_connection_ids, *parsed.selected_db_connection_ids])
        )
        source_ids = list(
            dict.fromkeys([*request.selected_source_ids, *parsed.selected_source_ids])
        )
        skill_names = list(dict.fromkeys([*request.selected_skills, *parsed.selected_skills]))
        mcp_names = list(
            dict.fromkeys([*request.selected_mcp_servers, *parsed.selected_mcp_servers])
        )

        extra_instructions: list[str] = []

        if skill_names:
            loaded_skills, missing_skills = load_skill_instructions(
                self._platform.settings, skill_names
            )
            if missing_skills:
                raise VectorError(
                    "invalid_skill",
                    f"Unknown Vector skill(s): {', '.join(missing_skills)}",
                    422,
                )
            for sname, sbody in loaded_skills:
                extra_instructions.append(
                    f"[Explicitly Invoked Vector Skill: /{sname}]\n"
                    f"Follow this skill procedure strictly for the current turn:\n{sbody}"
                )

        if mcp_names:
            missing_mcps = [m for m in mcp_names if m not in known_mcps]
            if missing_mcps:
                raise VectorError(
                    "invalid_mcp_server",
                    f"Unknown MCP server(s): {', '.join(missing_mcps)}",
                    422,
                )
            extra_instructions.append(
                f"The user explicitly invoked MCP server(s): {', '.join(mcp_names)}. "
                "Prefer tools prefixed with the selected MCP server(s) when relevant."
            )

        effective_filters = request.filters
        if source_ids:
            existing_sources = list(effective_filters.source_ids) if effective_filters else []
            merged_sources = list(dict.fromkeys([*existing_sources, *source_ids]))
            if effective_filters is None:
                effective_filters = VectorSearchFilters(source_ids=merged_sources)
            else:
                effective_filters = effective_filters.model_copy(
                    update={"source_ids": merged_sources}
                )
            extra_instructions.append(
                "Knowledge base search is explicitly scoped by @kb to the user-selected source_ids."
            )

        allowed_db_ids = set(db_ids) if db_ids else None
        if allowed_db_ids:
            extra_instructions.append(
                "External SQL tools are explicitly scoped by @db to the user-selected database "
                f"connection(s): {', '.join(str(x) for x in db_ids)}. "
                "Inspect their schema and query them as needed."
            )

        if target_subagent:
            extra_instructions.append(
                f"The user explicitly mentioned @{target_subagent}. "
                f"Delegate the core work to vector_delegate_subagent(specialist='{target_subagent}', ...) "
                "and synthesize the specialist's cited findings cleanly."
            )

        resolved = VectorResolvedInvocations(
            target_subagent=target_subagent,  # type: ignore[arg-type]
            selected_db_connection_ids=db_ids,
            selected_source_ids=source_ids,
            selected_skills=skill_names,
            selected_mcp_servers=mcp_names,
        )
        return (
            parsed.cleaned_message,
            resolved,
            extra_instructions,
            effective_filters,
            allowed_db_ids,
        )

    def capabilities(self) -> VectorAgentCapabilitiesResponse:
        settings = self._platform.settings
        tools = [
            "vector_search_knowledge",
            "vector_list_db_connections",
            "vector_get_db_schema",
            "vector_query_database",
            "vector_list_workspace_files",
            "vector_read_workspace_file",
            "vector_write_workspace_file",
            "vector_delegate_subagent",
            "agno_agentic_memory",
        ]
        if settings.web_fetch_enabled:
            tools.insert(7, "vector_fetch_webpage")
        return VectorAgentCapabilitiesResponse(
            agno_version=agno.__version__,
            db_schema=AGENT_DB_SCHEMA,
            llm_enabled=self.llm_enabled,
            llm_model=settings.llm_model if self.llm_enabled else None,
            memory_enabled=True,
            async_memory_queue=True,
            task_queue=True,
            workspace_enabled=True,
            web_fetch_enabled=settings.web_fetch_enabled,
            guardrails_enabled=settings.agent_guardrails_enabled,
            modes=["auto", "rag_first", "sql_first", "plan", "goal"],
            permission_modes=["ask_every", "default", "auto", "full_auto"],
            tools=tools,
            subagents=list(SUBAGENT_ROLES),
            skills=self.list_skills(),
            mcp_servers=[
                VectorMCPServerSummary(**item) for item in summarize_mcp_servers(settings)
            ],
        )

    async def _maybe_enqueue_memory(
        self,
        user_id: str,
        session_id: str,
        request: VectorAgentChatRequest,
        answer_text: str,
    ) -> UUID | None:
        if not (request.enable_memory and request.async_memory and answer_text.strip()):
            return None
        return await enqueue_memory_extraction(
            self._platform,
            user_id=user_id,
            session_id=session_id,
            user_message=request.message.strip(),
            assistant_answer=answer_text,
        )

    async def _save_run_context(
        self,
        *,
        user_id: str,
        session_id: str,
        run_id: str | None,
        mode: str,
        permission_mode: VectorPermissionMode,
        enable_mcp: bool,
        invocations: VectorResolvedInvocations | None,
        effective_filters: VectorSearchFilters | None,
        ledger: VectorTurnLedger,
        phase: str = "standard",
        project_id: str | None = None,
        execute_plan: bool = False,
        cleaned_message: str = "",
        plan_steps: list[VectorPlanStep] | None = None,
        top_k: int = DEFAULT_TOP_K,
        use_rerank: bool = DEFAULT_USE_RERANK,
        rewrite_query: bool = False,
    ) -> None:
        """保存暂停回合的资源范围、工作流阶段、检索参数和账本，供 /continue 恢复。"""
        if not run_id:
            return
        session = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if session is None or getattr(session, "user_id", None) != user_id:
            return
        sdata = dict(getattr(session, "session_data", None) or {})
        run_contexts = dict(sdata.get("run_contexts") or {})
        run_contexts[run_id] = {
            "mode": mode,
            "phase": phase,
            "permission_mode": permission_mode,
            "enable_mcp": enable_mcp,
            "execute_plan": execute_plan,
            "cleaned_message": cleaned_message,
            "plan": [p.model_dump(mode="json") for p in (plan_steps or [])],
            "top_k": top_k,
            "use_rerank": use_rerank,
            "rewrite_query": rewrite_query,
            "invocations": invocations.model_dump(mode="json") if invocations else None,
            "filters": effective_filters.model_dump(mode="json") if effective_filters else None,
            "artifacts_written": list(ledger.artifacts_written),
            "steps": [s.model_dump(mode="json") for s in ledger.steps],
            "fact_checked": ledger.fact_checked,
            "evidences": [e.model_dump(mode="json") for e in ledger.evidences],
            "sql_receipts": [r.model_dump(mode="json") for r in ledger.sql_receipts],
        }
        sdata["run_contexts"] = run_contexts
        if project_id:
            sdata.setdefault("project_id", project_id)
        session.session_data = sdata
        await self.db.upsert_session(session)

    async def _run_plan_phase(
        self,
        user_id: str,
        session_id: str,
        request: VectorAgentChatRequest,
        ledger: VectorTurnLedger,
        *,
        cleaned_message: str,
        invocation_instructions: list[str] | None = None,
        effective_filters: VectorSearchFilters | None = None,
        allowed_db_connection_ids: set[UUID] | None = None,
        turn_budget: _TurnBudget | None = None,
    ) -> tuple[
        str | None,
        list[VectorPlanStep],
        VectorTokenUsage,
        str | None,
        list[VectorPendingApproval],
    ]:
        """执行只读规划，将生成的 Markdown 计划写入产物目录。"""
        ro_tools = build_vector_tools(
            self._platform,
            user_id,
            ledger,
            default_top_k=request.top_k,
            default_use_rerank=request.use_rerank,
            default_rewrite=request.rewrite_query,
            default_filters=effective_filters if effective_filters is not None else request.filters,
            read_only=True,
            enable_subagents=False,
            turn_budget=turn_budget,
            allowed_db_connection_ids=allowed_db_connection_ids,
        )
        planner = self._build_agent(
            user_id,
            session_id,
            ro_tools,
            enable_memory=request.enable_memory,
            async_memory=True,
            tool_call_limit=4,
            turn_budget=turn_budget,
            permission_mode=request.permission_mode,
            enable_guardrails=request.enable_guardrails,
            strict_citations=request.strict_citations,
            extra_instructions=[
                *(invocation_instructions or []),
                "You are currently in READ-ONLY PLAN MODE.",
                "Inspect available knowledge, database schemas, or workspace files as needed, "
                "then output a concise, numbered step-by-step execution plan (1., 2., 3., ...).",
                "Do NOT modify files or assume unverified query results.",
            ],
        )
        plan_prompt = (
            f"Create an actionable numbered execution plan for the following request:\n\n"
            f"{cleaned_message}"
        )
        timeout_s = (
            turn_budget.remaining_seconds()
            if turn_budget
            else self._platform.settings.agent_turn_timeout_seconds
        )
        async with asyncio.timeout(timeout_s):
            output = await planner.arun(
                plan_prompt, user_id=user_id, session_id=session_id, stream=False
            )
        if turn_budget is not None:
            turn_budget.raise_if_exceeded()
        if getattr(output, "is_paused", False):
            pending = self._extract_pending_approvals(output)
            return (
                None,
                [],
                _extract_usage(getattr(output, "metrics", None)),
                getattr(output, "run_id", None),
                pending,
            )
        guardrail_msg = _guardrail_error_message(output)
        if guardrail_msg is not None:
            raise VectorError("guardrail_blocked", guardrail_msg, 422)
        plan_text = output.content if isinstance(output.content, str) else str(output.content or "")
        steps = _parse_plan_steps(plan_text)
        plan_path = f"plans/plan-{session_id[:16]}.md"
        write_workspace_artifact(
            self._platform,
            user_id,
            path=plan_path,
            content=f"# Vector Execution Plan ({session_id})\n\n"
            f"**Request**: {cleaned_message}\n\n"
            f"{plan_text.strip()}\n",
        )
        ledger.record_artifact(plan_path)
        return (
            plan_text,
            steps,
            _extract_usage(getattr(output, "metrics", None)),
            getattr(output, "run_id", None),
            [],
        )

    async def _prepare_turn(
        self,
        user_id: str,
        request: VectorAgentChatRequest,
        *,
        mcp_toolkits: list,
        tool_call_limit: int = 8,
        extra_instructions: list[str] | None = None,
        turn_budget: _TurnBudget | None = None,
        prompt_override: str | None = None,
        effective_filters: VectorSearchFilters | None = None,
        allowed_db_connection_ids: set[UUID] | None = None,
        force_enable_subagents: bool = False,
    ) -> tuple[Agent, VectorTurnLedger, str, str]:
        session_id = request.session_id or uuid4().hex
        ledger = VectorTurnLedger()
        tools = build_vector_tools(
            self._platform,
            user_id,
            ledger,
            default_top_k=request.top_k,
            default_use_rerank=request.use_rerank,
            default_rewrite=request.rewrite_query,
            default_filters=effective_filters if effective_filters is not None else request.filters,
            read_only=False,
            enable_subagents=request.enable_subagents or force_enable_subagents,
            turn_budget=turn_budget,
            allowed_db_connection_ids=allowed_db_connection_ids,
        )
        all_tools = [*tools, *mcp_toolkits]
        agent = self._build_agent(
            user_id,
            session_id,
            all_tools,
            enable_memory=request.enable_memory,
            async_memory=request.async_memory,
            tool_call_limit=tool_call_limit,
            extra_instructions=extra_instructions,
            turn_budget=turn_budget,
            permission_mode=request.permission_mode,
            enable_guardrails=request.enable_guardrails,
            strict_citations=request.strict_citations,
        )

        prompt = (prompt_override if prompt_override is not None else request.message).strip()
        if request.mode == "rag_first":
            pre_rag = await tools[0](query=prompt, mode="hybrid", top_k=request.top_k)
            prompt = (
                f"{prompt}\n\n"
                "[Vector Pre-Retrieved Enterprise Evidence]\n"
                f"{pre_rag}\n\n"
                "Ground your answer in these [ref:E#] blocks, or call additional Vector tools if needed."
            )
        elif request.mode == "sql_first":
            pre_dbs = await tools[1]()
            prompt = (
                f"{prompt}\n\n"
                "[Vector Available External Databases]\n"
                f"{pre_dbs}\n\n"
                "Inspect table schemas and run safe read-only SQL via Vector tools to answer."
            )
        return agent, ledger, session_id, prompt

    async def _record_agent_trace(
        self,
        *,
        user_id: str,
        kind: str,
        request: VectorAgentChatRequest,
        response: VectorAgentChatResponse,
        latency_ms: int,
    ) -> None:
        from ..eval_center.contracts import VectorSpanRecord
        from ..eval_center.telemetry import compute_grounding_scores

        spans: list[VectorSpanRecord] = []
        offset = 0
        for step in response.steps:
            spans.append(
                VectorSpanRecord(
                    span_name=f"agent.tool.{step.tool_name}",
                    component=step.tool_name,
                    openinference_kind="AGENT" if "subagent" in step.tool_name else "TOOL",
                    status="ok"
                    if step.status == "succeeded"
                    else ("blocked" if step.status == "blocked" else "error"),
                    start_ms=offset,
                    duration_ms=max(0, int(step.duration_ms)),
                    attributes={"summary": step.summary[:200]},
                )
            )
            offset += max(0, int(step.duration_ms))
        spans.append(
            VectorSpanRecord(
                span_name="agent.citation_verify",
                component="VectorCitationVerifier",
                openinference_kind="GUARDRAIL",
                status="ok" if not response.invalid_citations else "error",
                start_ms=offset,
                duration_ms=1,
                attributes={
                    "rag_citations": len(response.citations),
                    "sql_citations": len(response.sql_citations),
                    "invalid": len(response.invalid_citations),
                },
            )
        )
        scores = compute_grounding_scores(
            answer=response.answer,
            contexts=[ev.parent_content or ev.content for ev in response.evidences],
            valid_citations=len(response.citations),
            invalid_citations=len(response.invalid_citations),
            sql_citations=len(response.sql_citations),
        )
        await self._platform.telemetry.record_trace(
            user_id=user_id,
            kind=kind,
            status=response.status,
            session_id=response.session_id,
            mode=response.mode,
            query=request.message.strip(),
            answer=response.answer,
            latency_ms=latency_ms,
            prompt_tokens=response.usage.prompt_tokens or 0,
            completion_tokens=response.usage.completion_tokens or 0,
            total_tokens=response.usage.total_tokens or 0,
            citation_count=len(response.citations) + len(response.sql_citations),
            invalid_citation_count=len(response.invalid_citations),
            tool_count=len(response.steps),
            spans=spans,
            scores=scores,
            warnings=response.warnings,
        )

    async def chat(self, user_id: str, request: VectorAgentChatRequest) -> VectorAgentChatResponse:
        """同步执行一轮 Agent 对话，并按指定模式处理工具和引用。"""
        started = perf_counter()
        model_override = await self.resolve_user_model(user_id)
        if (
            not request.strict_citations
            and getattr(self._platform.rag, "fact_model", None) is not None
        ):
            request = request.model_copy(update={"strict_citations": True})
        model_token = _active_user_model.set(model_override)
        try:
            response = await self._run_chat(user_id, request)
        except VectorError as exc:
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="agent_chat",
                status="failed",
                session_id=request.session_id,
                mode=request.mode,
                query=request.message.strip(),
                latency_ms=round(1000 * (perf_counter() - started)),
                warnings=[exc.code],
            )
            raise
        finally:
            _active_user_model.reset(model_token)
        await self._record_agent_trace(
            user_id=user_id,
            kind="agent_chat",
            request=request,
            response=response,
            latency_ms=round(1000 * (perf_counter() - started)),
        )
        return response

    async def _run_chat(
        self, user_id: str, request: VectorAgentChatRequest
    ) -> VectorAgentChatResponse:
        if not self.llm_enabled and _active_user_model.get() is None:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

        session_id = request.session_id or uuid4().hex
        turn_budget = self._new_turn_budget()
        (
            cleaned_message,
            resolved_invocations,
            invocation_instructions,
            effective_filters,
            allowed_db_ids,
        ) = self._resolve_turn_invocations(request)

        async with locked_session(self._platform.engine, "agent_session", user_id, session_id):
            return await self._run_chat_locked(
                user_id=user_id,
                session_id=session_id,
                request=request,
                turn_budget=turn_budget,
                cleaned_message=cleaned_message,
                resolved_invocations=resolved_invocations,
                invocation_instructions=invocation_instructions,
                effective_filters=effective_filters,
                allowed_db_ids=allowed_db_ids,
            )

    async def _run_chat_locked(
        self,
        *,
        user_id: str,
        session_id: str,
        request: VectorAgentChatRequest,
        turn_budget: _TurnBudget,
        cleaned_message: str,
        resolved_invocations: VectorResolvedInvocations,
        invocation_instructions: list[str],
        effective_filters: VectorSearchFilters | None,
        allowed_db_ids: set[UUID] | None,
    ) -> VectorAgentChatResponse:
        async with open_mcp_toolkits(
            self._platform.settings,
            enabled=request.enable_mcp or bool(resolved_invocations.selected_mcp_servers),
            server_names=resolved_invocations.selected_mcp_servers or None,
        ) as (
            mcp_toolkits,
            mcp_warnings,
        ):
            if request.mode == "plan":
                ledger = VectorTurnLedger(warnings=list(mcp_warnings))
                try:
                    plan_text, plan_steps, usage, run_id, pending = await self._run_plan_phase(
                        user_id,
                        session_id,
                        request,
                        ledger,
                        cleaned_message=cleaned_message,
                        invocation_instructions=invocation_instructions,
                        effective_filters=effective_filters,
                        allowed_db_connection_ids=allowed_db_ids,
                        turn_budget=turn_budget,
                    )
                except InputCheckError as exc:
                    raise VectorError("guardrail_blocked", str(exc), 422) from None
                except VectorError:
                    raise
                except TimeoutError:
                    raise _TurnBudgetExceeded(
                        "agent_turn_timeout",
                        "Vector Agent turn exceeded maximum execution time",
                        504,
                    ) from None
                except Exception:
                    turn_budget.raise_if_exceeded()
                    raise VectorError(
                        "agent_execution_failed",
                        "Vector Agent could not generate the plan",
                        503,
                    ) from None

                if pending or plan_text is None:
                    await self._save_run_context(
                        user_id=user_id,
                        project_id=request.project_id,
                        session_id=session_id,
                        run_id=run_id,
                        mode="plan",
                        phase="plan_planning",
                        permission_mode=request.permission_mode,
                        enable_mcp=request.enable_mcp,
                        execute_plan=request.execute_plan,
                        cleaned_message=cleaned_message,
                        plan_steps=plan_steps,
                        top_k=request.top_k,
                        use_rerank=request.use_rerank,
                        rewrite_query=request.rewrite_query,
                        invocations=resolved_invocations,
                        effective_filters=effective_filters,
                        ledger=ledger,
                    )
                    names = ", ".join(p.tool_name for p in pending) or "requested tool"
                    return VectorAgentChatResponse(
                        status="awaiting_approval",
                        session_id=session_id,
                        run_id=run_id,
                        mode="plan",
                        permission_mode=request.permission_mode,
                        invocations=resolved_invocations,
                        answer=f"Awaiting user approval before executing: {names}.",
                        evidences=ledger.evidences,
                        sql_receipts=ledger.sql_receipts,
                        steps=ledger.steps,
                        plan=plan_steps,
                        pending_approvals=pending,
                        iterations=1,
                        artifacts_written=ledger.artifacts_written,
                        usage=usage,
                        warnings=[*ledger.warnings, "awaiting_approval"],
                    )

                if not request.execute_plan:
                    mem_job_id = await self._maybe_enqueue_memory(
                        user_id, session_id, request, plan_text
                    )
                    _, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                        plan_text, ledger, strict_citations=False
                    )
                    return VectorAgentChatResponse(
                        status="planned",
                        session_id=session_id,
                        run_id=run_id,
                        mode="plan",
                        permission_mode=request.permission_mode,
                        invocations=resolved_invocations,
                        answer=plan_text,
                        citations=citations,
                        invalid_citations=invalid,
                        sql_citations=sql_cites,
                        evidences=ledger.evidences,
                        sql_receipts=ledger.sql_receipts,
                        steps=ledger.steps,
                        plan=plan_steps,
                        iterations=1,
                        artifacts_written=ledger.artifacts_written,
                        memory_job_id=mem_job_id,
                        usage=usage,
                        warnings=warnings,
                    )

                # 执行已经批准的计划。
                exec_tools = build_vector_tools(
                    self._platform,
                    user_id,
                    ledger,
                    default_top_k=request.top_k,
                    default_use_rerank=request.use_rerank,
                    default_rewrite=request.rewrite_query,
                    default_filters=(
                        effective_filters if effective_filters is not None else request.filters
                    ),
                    enable_subagents=(
                        request.enable_subagents or bool(resolved_invocations.target_subagent)
                    ),
                    turn_budget=turn_budget,
                    allowed_db_connection_ids=allowed_db_ids,
                )
                executor = self._build_agent(
                    user_id,
                    session_id,
                    [*exec_tools, *mcp_toolkits],
                    enable_memory=request.enable_memory,
                    async_memory=request.async_memory,
                    tool_call_limit=10,
                    extra_instructions=invocation_instructions or None,
                    turn_budget=turn_budget,
                    permission_mode=request.permission_mode,
                    enable_guardrails=request.enable_guardrails,
                    strict_citations=request.strict_citations,
                )
                exec_prompt = (
                    f"Execute this approved plan completely for the user's request.\n\n"
                    f"Original request: {cleaned_message}\n\n"
                    f"Approved plan:\n{plan_text}\n\n"
                    "Cite every retrieved fact with [ref:E#] and SQL metric with [sql:Q#]."
                )
                try:
                    async with asyncio.timeout(turn_budget.remaining_seconds()):
                        out = await executor.arun(
                            exec_prompt, user_id=user_id, session_id=session_id, stream=False
                        )
                    turn_budget.raise_if_exceeded()
                except InputCheckError as exc:
                    raise VectorError("guardrail_blocked", str(exc), 422) from None
                except VectorError:
                    raise
                except TimeoutError:
                    raise _TurnBudgetExceeded(
                        "agent_turn_timeout",
                        "Vector Agent turn exceeded maximum execution time",
                        504,
                    ) from None
                except Exception:
                    turn_budget.raise_if_exceeded()
                    raise VectorError(
                        "agent_execution_failed",
                        "Vector Agent could not execute the approved plan",
                        503,
                    ) from None

                usage = add_usage(usage, _extract_usage(getattr(out, "metrics", None)))
                if getattr(out, "is_paused", False):
                    exec_run_id = getattr(out, "run_id", run_id)
                    exec_pending = self._extract_pending_approvals(out)
                    await self._save_run_context(
                        user_id=user_id,
                        project_id=request.project_id,
                        session_id=session_id,
                        run_id=exec_run_id,
                        mode="plan",
                        phase="plan_execution",
                        permission_mode=request.permission_mode,
                        enable_mcp=request.enable_mcp,
                        execute_plan=True,
                        cleaned_message=cleaned_message,
                        plan_steps=plan_steps,
                        top_k=request.top_k,
                        use_rerank=request.use_rerank,
                        rewrite_query=request.rewrite_query,
                        invocations=resolved_invocations,
                        effective_filters=effective_filters,
                        ledger=ledger,
                    )
                    names = ", ".join(p.tool_name for p in exec_pending) or "requested tool"
                    return VectorAgentChatResponse(
                        status="awaiting_approval",
                        session_id=session_id,
                        run_id=exec_run_id,
                        mode="plan",
                        permission_mode=request.permission_mode,
                        invocations=resolved_invocations,
                        answer=f"Awaiting user approval before executing: {names}.",
                        evidences=ledger.evidences,
                        sql_receipts=ledger.sql_receipts,
                        steps=ledger.steps,
                        plan=plan_steps,
                        pending_approvals=exec_pending,
                        iterations=2,
                        artifacts_written=ledger.artifacts_written,
                        usage=usage,
                        warnings=[*ledger.warnings, "awaiting_approval"],
                    )
                guardrail_msg = _guardrail_error_message(out)
                if guardrail_msg is not None:
                    raise VectorError("guardrail_blocked", guardrail_msg, 422)

                answer_text = (
                    out.content if isinstance(out.content, str) else str(out.content or "")
                )
                for step in plan_steps:
                    step.status = "done"
                answer_text, grounding_usage = await self._ground_turn(
                    user_id,
                    cleaned_message,
                    answer_text,
                    ledger,
                    strict_citations=request.strict_citations,
                    turn_budget=turn_budget,
                    filters=effective_filters,
                    top_k=request.top_k,
                    use_rerank=request.use_rerank,
                )
                usage = add_usage(usage, grounding_usage)
                status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                    answer_text, ledger, strict_citations=request.strict_citations
                )
                await self._save_run_display(
                    user_id=user_id,
                    project_id=request.project_id,
                    session_id=session_id,
                    run_id=getattr(out, "run_id", run_id),
                    user_message=request.message.strip(),
                    answer=answer_text,
                    evidences=ledger.evidences,
                    citations=citations,
                )
                mem_job_id = await self._maybe_enqueue_memory(
                    user_id, session_id, request, answer_text
                )
                return VectorAgentChatResponse(
                    status=status,
                    session_id=session_id,
                    run_id=getattr(out, "run_id", run_id),
                    mode="plan",
                    permission_mode=request.permission_mode,
                    invocations=resolved_invocations,
                    answer=answer_text,
                    citations=citations,
                    invalid_citations=invalid,
                    sql_citations=sql_cites,
                    evidences=ledger.evidences,
                    sql_receipts=ledger.sql_receipts,
                    steps=ledger.steps,
                    plan=plan_steps,
                    iterations=2,
                    artifacts_written=ledger.artifacts_written,
                    memory_job_id=mem_job_id,
                    usage=usage,
                    warnings=warnings,
                )

            if request.mode == "goal":
                ledger = VectorTurnLedger(warnings=list(mcp_warnings))
                total_usage = VectorTokenUsage()
                plan_steps = [
                    VectorPlanStep(
                        step_id="G1",
                        title="Gather grounded facts via RAG, SQL, workspace, web, or subagents",
                        tool_hint="auto",
                        status="in_progress",
                    ),
                    VectorPlanStep(
                        step_id="G2",
                        title="Verify all [ref:E#] / [sql:Q#] citations and produce complete deliverable",
                        tool_hint="auto",
                        status="pending",
                    ),
                ]
                goal_tools = build_vector_tools(
                    self._platform,
                    user_id,
                    ledger,
                    default_top_k=request.top_k,
                    default_use_rerank=request.use_rerank,
                    default_rewrite=request.rewrite_query,
                    default_filters=(
                        effective_filters if effective_filters is not None else request.filters
                    ),
                    enable_subagents=(
                        request.enable_subagents or bool(resolved_invocations.target_subagent)
                    ),
                    turn_budget=turn_budget,
                    allowed_db_connection_ids=allowed_db_ids,
                )
                goal_agent = self._build_agent(
                    user_id,
                    session_id,
                    [*goal_tools, *mcp_toolkits],
                    enable_memory=request.enable_memory,
                    async_memory=request.async_memory,
                    tool_call_limit=12,
                    turn_budget=turn_budget,
                    permission_mode=request.permission_mode,
                    enable_guardrails=request.enable_guardrails,
                    strict_citations=request.strict_citations,
                    extra_instructions=[
                        *invocation_instructions,
                        "You are running in autonomous GOAL MODE.",
                        "Pursue the user's goal thoroughly using Vector tools and specialist subagents.",
                        f"Append {GOAL_COMPLETE_MARKER} on a final line ONLY when every part of the goal "
                        "is verified with exact [ref:E#] / [sql:Q#] citations (and saved artifacts if requested).",
                    ],
                )
                answer_text = ""
                run_id = None
                iterations = 0
                current_prompt = (
                    f"Goal to achieve completely:\n{cleaned_message}\n\n"
                    f"When all requirements are verified, finish with {GOAL_COMPLETE_MARKER}."
                )
                for idx in range(1, request.max_goal_iterations + 1):
                    iterations = idx
                    try:
                        async with asyncio.timeout(turn_budget.remaining_seconds()):
                            out = await goal_agent.arun(
                                current_prompt, user_id=user_id, session_id=session_id, stream=False
                            )
                        turn_budget.raise_if_exceeded()
                    except InputCheckError as exc:
                        raise VectorError("guardrail_blocked", str(exc), 422) from None
                    except VectorError:
                        raise
                    except TimeoutError:
                        raise _TurnBudgetExceeded(
                            "agent_turn_timeout",
                            "Vector Agent turn exceeded maximum execution time",
                            504,
                        ) from None
                    except Exception:
                        turn_budget.raise_if_exceeded()
                        raise VectorError(
                            "agent_execution_failed",
                            "Vector Goal Agent could not complete the iteration",
                            503,
                        ) from None
                    run_id = getattr(out, "run_id", run_id)
                    total_usage = add_usage(
                        total_usage, _extract_usage(getattr(out, "metrics", None))
                    )
                    if getattr(out, "is_paused", False):
                        goal_pending = self._extract_pending_approvals(out)
                        await self._save_run_context(
                            user_id=user_id,
                            project_id=request.project_id,
                            session_id=session_id,
                            run_id=run_id,
                            mode="goal",
                            phase="goal",
                            permission_mode=request.permission_mode,
                            enable_mcp=request.enable_mcp,
                            cleaned_message=cleaned_message,
                            plan_steps=plan_steps,
                            top_k=request.top_k,
                            use_rerank=request.use_rerank,
                            rewrite_query=request.rewrite_query,
                            invocations=resolved_invocations,
                            effective_filters=effective_filters,
                            ledger=ledger,
                        )
                        names = ", ".join(p.tool_name for p in goal_pending) or "requested tool"
                        return VectorAgentChatResponse(
                            status="awaiting_approval",
                            session_id=session_id,
                            run_id=run_id,
                            mode="goal",
                            permission_mode=request.permission_mode,
                            invocations=resolved_invocations,
                            answer=f"Awaiting user approval before executing: {names}.",
                            evidences=ledger.evidences,
                            sql_receipts=ledger.sql_receipts,
                            steps=ledger.steps,
                            plan=plan_steps,
                            pending_approvals=goal_pending,
                            iterations=iterations,
                            artifacts_written=ledger.artifacts_written,
                            usage=total_usage,
                            warnings=[*ledger.warnings, "awaiting_approval"],
                        )
                    guardrail_msg = _guardrail_error_message(out)
                    if guardrail_msg is not None:
                        raise VectorError("guardrail_blocked", guardrail_msg, 422)
                    raw_text = (
                        out.content if isinstance(out.content, str) else str(out.content or "")
                    )
                    marked_done = GOAL_COMPLETE_MARKER in raw_text
                    answer_text = raw_text.replace(GOAL_COMPLETE_MARKER, "").strip()
                    status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                        answer_text, ledger, strict_citations=request.strict_citations
                    )
                    if marked_done and status == "succeeded" and not invalid:
                        for step in plan_steps:
                            step.status = "done"
                        break
                    if idx < request.max_goal_iterations:
                        issues: list[str] = []
                        if not marked_done:
                            issues.append("Goal was not yet marked complete with [GOAL_COMPLETE].")
                        if invalid:
                            issues.append(f"Remove invalid fabricated citations: {invalid}.")
                        if "missing_citations" in warnings:
                            issues.append("Include exact inline [ref:E#] or [sql:Q#] citations.")
                        current_prompt = (
                            "Verification feedback before completing the goal:\n- "
                            + "\n- ".join(issues)
                            + f"\nFix these gaps and conclude with {GOAL_COMPLETE_MARKER}."
                        )
                else:
                    if status == "succeeded":
                        for step in plan_steps:
                            step.status = "done"
                    else:
                        plan_steps[0].status = "done"
                        plan_steps[1].status = "in_progress"
                        if "goal_iteration_budget_reached" not in warnings:
                            ledger.warnings.append("goal_iteration_budget_reached")

                answer_text, grounding_usage = await self._ground_turn(
                    user_id,
                    cleaned_message,
                    answer_text,
                    ledger,
                    strict_citations=request.strict_citations,
                    turn_budget=turn_budget,
                    filters=effective_filters,
                    top_k=request.top_k,
                    use_rerank=request.use_rerank,
                )
                total_usage = add_usage(total_usage, grounding_usage)
                status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                    answer_text, ledger, strict_citations=request.strict_citations
                )
                if status != "succeeded":
                    plan_steps[-1].status = "in_progress"
                await self._save_run_display(
                    user_id=user_id,
                    project_id=request.project_id,
                    session_id=session_id,
                    run_id=run_id,
                    user_message=request.message.strip(),
                    answer=answer_text,
                    evidences=ledger.evidences,
                    citations=citations,
                )
                mem_job_id = await self._maybe_enqueue_memory(
                    user_id, session_id, request, answer_text
                )
                return VectorAgentChatResponse(
                    status=status,
                    session_id=session_id,
                    run_id=run_id,
                    mode="goal",
                    permission_mode=request.permission_mode,
                    invocations=resolved_invocations,
                    answer=answer_text,
                    citations=citations,
                    invalid_citations=invalid,
                    sql_citations=sql_cites,
                    evidences=ledger.evidences,
                    sql_receipts=ledger.sql_receipts,
                    steps=ledger.steps,
                    plan=plan_steps,
                    iterations=iterations,
                    artifacts_written=ledger.artifacts_written,
                    memory_job_id=mem_job_id,
                    usage=total_usage,
                    warnings=warnings,
                )

            # 在标准对话模式中使用自动、优先检索或优先 SQL 的策略。
            agent, ledger, session_id, prompt = await self._prepare_turn(
                user_id,
                request,
                mcp_toolkits=mcp_toolkits,
                extra_instructions=invocation_instructions or None,
                turn_budget=turn_budget,
                prompt_override=cleaned_message,
                effective_filters=effective_filters,
                allowed_db_connection_ids=allowed_db_ids,
                force_enable_subagents=bool(resolved_invocations.target_subagent),
            )
            ledger.warnings.extend(mcp_warnings)
            try:
                async with asyncio.timeout(turn_budget.remaining_seconds()):
                    output = await agent.arun(
                        prompt, user_id=user_id, session_id=session_id, stream=False
                    )
                turn_budget.raise_if_exceeded()
            except InputCheckError as exc:
                raise VectorError("guardrail_blocked", str(exc), 422) from None
            except VectorError:
                raise
            except TimeoutError:
                raise _TurnBudgetExceeded(
                    "agent_turn_timeout",
                    "Vector Agent turn exceeded maximum execution time",
                    504,
                ) from None
            except Exception:
                turn_budget.raise_if_exceeded()
                if turn_budget.provider_auth_failed:
                    raise turn_budget.provider_error() from None
                raise VectorError(
                    "agent_execution_failed", "Vector Agent could not complete the request", 503
                ) from None

            if getattr(output, "status", None) == RunStatus.error:
                if turn_budget.provider_auth_failed:
                    raise turn_budget.provider_error()
                err_detail = str(getattr(output, "content", None) or "")
                lower_err = err_detail.lower()
                if (
                    "guardrail" in lower_err
                    or "prompt injection" in lower_err
                    or "input check" in lower_err
                    or "blocked by" in lower_err
                    or "pii" in lower_err
                ):
                    raise VectorError(
                        "input_guardrail_blocked",
                        err_detail or "Input rejected by safety guardrail",
                        422,
                    )
                raise turn_budget.provider_error()

            if getattr(output, "is_paused", False):
                paused_run_id = getattr(output, "run_id", None)
                pending = self._extract_pending_approvals(output)
                await self._save_run_context(
                    user_id=user_id,
                    project_id=request.project_id,
                    session_id=session_id,
                    run_id=paused_run_id,
                    mode=request.mode,
                    phase="standard",
                    permission_mode=request.permission_mode,
                    enable_mcp=request.enable_mcp,
                    cleaned_message=cleaned_message,
                    top_k=request.top_k,
                    use_rerank=request.use_rerank,
                    rewrite_query=request.rewrite_query,
                    invocations=resolved_invocations,
                    effective_filters=effective_filters,
                    ledger=ledger,
                )
                names = ", ".join(p.tool_name for p in pending) or "requested tool"
                return VectorAgentChatResponse(
                    status="awaiting_approval",
                    session_id=session_id,
                    run_id=paused_run_id,
                    mode=request.mode,
                    permission_mode=request.permission_mode,
                    invocations=resolved_invocations,
                    answer=f"Awaiting user approval before executing: {names}.",
                    evidences=ledger.evidences,
                    sql_receipts=ledger.sql_receipts,
                    steps=ledger.steps,
                    pending_approvals=pending,
                    artifacts_written=ledger.artifacts_written,
                    usage=_extract_usage(getattr(output, "metrics", None)),
                    warnings=[*ledger.warnings, "awaiting_approval"],
                )

            guardrail_msg = _guardrail_error_message(output)
            if guardrail_msg is not None:
                raise VectorError("guardrail_blocked", guardrail_msg, 422)

            answer_text = (
                output.content if isinstance(output.content, str) else str(output.content or "")
            )
            answer_text, grounding_usage = await self._ground_turn(
                user_id,
                cleaned_message,
                answer_text,
                ledger,
                strict_citations=request.strict_citations,
                turn_budget=turn_budget,
                filters=effective_filters,
                top_k=request.top_k,
                use_rerank=request.use_rerank,
            )
            status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                answer_text, ledger, strict_citations=request.strict_citations
            )
            mem_job_id = await self._maybe_enqueue_memory(user_id, session_id, request, answer_text)
            final_run_id = getattr(output, "run_id", None)
            await self._save_run_display(
                user_id=user_id,
                project_id=request.project_id,
                session_id=session_id,
                run_id=final_run_id,
                user_message=request.message.strip(),
                answer=answer_text,
                evidences=ledger.evidences,
                citations=citations,
            )
            return VectorAgentChatResponse(
                status=status,
                session_id=session_id,
                run_id=final_run_id,
                mode=request.mode,
                permission_mode=request.permission_mode,
                invocations=resolved_invocations,
                answer=answer_text,
                citations=citations,
                invalid_citations=invalid,
                sql_citations=sql_cites,
                evidences=ledger.evidences,
                sql_receipts=ledger.sql_receipts,
                steps=ledger.steps,
                artifacts_written=ledger.artifacts_written,
                memory_job_id=mem_job_id,
                usage=add_usage(_extract_usage(getattr(output, "metrics", None)), grounding_usage),
                warnings=warnings,
            )

    async def stream_chat(
        self, user_id: str, request: VectorAgentChatRequest
    ) -> AsyncIterator[str]:
        """通过 SSE 发送工具步骤、回答增量和最终核验的引用。"""
        model_override = await self.resolve_user_model(user_id)
        if not self.llm_enabled and model_override is None:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
        if (
            not request.strict_citations
            and getattr(self._platform.rag, "fact_model", None) is not None
        ):
            request = request.model_copy(update={"strict_citations": True})
        model_token = _active_user_model.set(model_override)
        try:
            async for chunk in self._stream_chat_inner(user_id, request):
                yield chunk
        finally:
            _active_user_model.reset(model_token)

    async def _stream_chat_inner(
        self, user_id: str, request: VectorAgentChatRequest
    ) -> AsyncIterator[str]:

        if request.mode in {"plan", "goal"}:
            try:
                res = await self.chat(user_id, request)
            except VectorError as exc:
                yield _sse("error", {"code": exc.code, "message": str(exc)})
                return
            for step in res.steps:
                yield _sse("step", step.model_dump(mode="json"))
            if res.plan:
                yield _sse("plan", {"steps": [p.model_dump(mode="json") for p in res.plan]})
            if res.evidences or res.sql_receipts:
                yield _sse(
                    "evidences",
                    {
                        "evidences": [item.model_dump(mode="json") for item in res.evidences],
                        "sql_receipts": [item.model_dump(mode="json") for item in res.sql_receipts],
                    },
                )
            if res.status == "awaiting_approval":
                yield _sse(
                    "approval_required",
                    {
                        "session_id": res.session_id,
                        "run_id": res.run_id,
                        "permission_mode": res.permission_mode,
                        "invocations": (
                            res.invocations.model_dump(mode="json") if res.invocations else None
                        ),
                        "pending_approvals": [
                            p.model_dump(mode="json") for p in res.pending_approvals
                        ],
                    },
                )
            elif res.answer:
                yield _sse("delta", {"text": res.answer})
            yield _sse("final", res.model_dump(mode="json"))
            return

        started = perf_counter()
        session_id = request.session_id or uuid4().hex
        turn_budget = self._new_turn_budget()
        try:
            (
                cleaned_message,
                resolved_invocations,
                invocation_instructions,
                effective_filters,
                allowed_db_ids,
            ) = self._resolve_turn_invocations(request)
        except VectorError as exc:
            yield _sse("error", {"code": exc.code, "message": str(exc)})
            return
        async with locked_session(self._platform.engine, "agent_session", user_id, session_id):
            async with open_mcp_toolkits(
                self._platform.settings,
                enabled=request.enable_mcp or bool(resolved_invocations.selected_mcp_servers),
                server_names=resolved_invocations.selected_mcp_servers or None,
            ) as (
                mcp_toolkits,
                mcp_warnings,
            ):
                agent, ledger, session_id, prompt = await self._prepare_turn(
                    user_id,
                    request.model_copy(update={"session_id": session_id}),
                    mcp_toolkits=mcp_toolkits,
                    extra_instructions=invocation_instructions or None,
                    turn_budget=turn_budget,
                    prompt_override=cleaned_message,
                    effective_filters=effective_filters,
                    allowed_db_connection_ids=allowed_db_ids,
                    force_enable_subagents=bool(resolved_invocations.target_subagent),
                )
                ledger.warnings.extend(mcp_warnings)
                emitted_steps = 0
                for step in ledger.steps:
                    yield _sse("step", step.model_dump(mode="json"))
                    emitted_steps += 1

                chunks: list[str] = []
                stream = AnswerStream(request, ledger)
                run_id: str | None = None
                usage = VectorTokenUsage()
                paused_event: object | None = None
                try:
                    async with asyncio.timeout(turn_budget.remaining_seconds()):
                        async for event in agent.arun(
                            prompt,
                            user_id=user_id,
                            session_id=session_id,
                            stream=True,
                            stream_events=True,
                        ):
                            turn_budget.raise_if_exceeded()
                            ev_name = getattr(event, "event", None)
                            if getattr(event, "run_id", None):
                                run_id = event.run_id
                            if request.stream_draft and stream.starts_thinking(event):
                                yield _sse("thinking", {})
                            if ev_name == RunEvent.run_content.value:
                                piece = getattr(event, "content", None)
                                if isinstance(piece, str) and piece:
                                    chunks.append(piece)
                                    if delta := stream.push(piece):
                                        yield _sse("delta", {"text": delta})
                                    if stream.previewing:
                                        yield _sse("draft", {"text": stream.draft_piece(piece)})
                            elif ev_name in {
                                RunEvent.tool_call_completed.value,
                                RunEvent.tool_call_error.value,
                            }:
                                while emitted_steps < len(ledger.steps):
                                    yield _sse(
                                        "step",
                                        ledger.steps[emitted_steps].model_dump(mode="json"),
                                    )
                                    emitted_steps += 1
                            elif ev_name == RunEvent.run_completed.value:
                                usage = _extract_usage(getattr(event, "metrics", None))
                                if not chunks and isinstance(getattr(event, "content", None), str):
                                    chunks.append(event.content)
                                    if delta := stream.push(event.content):
                                        yield _sse("delta", {"text": delta})
                            elif ev_name == RunEvent.run_paused.value:
                                # 让 Agno 的异步生成器自然结束，否则暂停的运行会被保存为已取消。
                                paused_event = event
                            elif ev_name == RunEvent.run_error.value:
                                turn_budget.raise_if_exceeded()
                                if turn_budget.provider_auth_failed:
                                    raise turn_budget.provider_error()
                                guardrail_msg = _guardrail_error_message(event)
                                if guardrail_msg is not None:
                                    await self._platform.telemetry.record_trace(
                                        user_id=user_id,
                                        kind="agent_stream",
                                        status="failed",
                                        session_id=session_id,
                                        mode=request.mode,
                                        query=request.message.strip(),
                                        latency_ms=round(1000 * (perf_counter() - started)),
                                        warnings=[*ledger.warnings, "guardrail_blocked"],
                                    )
                                    yield _sse(
                                        "error",
                                        {"code": "guardrail_blocked", "message": guardrail_msg},
                                    )
                                    return
                                yield _sse(
                                    "error",
                                    {
                                        "code": "agent_execution_failed",
                                        "message": "Vector Agent stream failed",
                                    },
                                )
                                return
                    turn_budget.raise_if_exceeded()
                except InputCheckError as exc:
                    await self._platform.telemetry.record_trace(
                        user_id=user_id,
                        kind="agent_stream",
                        status="failed",
                        session_id=session_id,
                        mode=request.mode,
                        query=request.message.strip(),
                        latency_ms=round(1000 * (perf_counter() - started)),
                        warnings=[*ledger.warnings, "guardrail_blocked"],
                    )
                    yield _sse("error", {"code": "guardrail_blocked", "message": str(exc)})
                    return
                except VectorError as exc:
                    await self._platform.telemetry.record_trace(
                        user_id=user_id,
                        kind="agent_stream",
                        status="failed",
                        session_id=session_id,
                        mode=request.mode,
                        query=request.message.strip(),
                        latency_ms=round(1000 * (perf_counter() - started)),
                        warnings=[*ledger.warnings, exc.code],
                    )
                    yield _sse("error", {"code": exc.code, "message": str(exc)})
                    return
                except TimeoutError:
                    await self._platform.telemetry.record_trace(
                        user_id=user_id,
                        kind="agent_stream",
                        status="failed",
                        session_id=session_id,
                        mode=request.mode,
                        query=request.message.strip(),
                        latency_ms=round(1000 * (perf_counter() - started)),
                        warnings=[*ledger.warnings, "agent_turn_timeout"],
                    )
                    yield _sse(
                        "error",
                        {
                            "code": "agent_turn_timeout",
                            "message": "Vector Agent turn exceeded maximum execution time",
                        },
                    )
                    return
                except Exception:
                    if turn_budget.exceeded_code is not None:
                        code = turn_budget.exceeded_code
                        msg = turn_budget.exceeded_message or "Vector Agent turn budget exceeded"
                    else:
                        code = "agent_execution_failed"
                        msg = "Vector Agent stream failed"
                    await self._platform.telemetry.record_trace(
                        user_id=user_id,
                        kind="agent_stream",
                        status="failed",
                        session_id=session_id,
                        mode=request.mode,
                        query=request.message.strip(),
                        latency_ms=round(1000 * (perf_counter() - started)),
                        warnings=[*ledger.warnings, code],
                    )
                    yield _sse("error", {"code": code, "message": msg})
                    return

                while emitted_steps < len(ledger.steps):
                    yield _sse("step", ledger.steps[emitted_steps].model_dump(mode="json"))
                    emitted_steps += 1

                if paused_event is not None:
                    paused_run_id = run_id or getattr(paused_event, "run_id", None)
                    pending = self._extract_pending_approvals(paused_event)
                    await self._save_run_context(
                        user_id=user_id,
                        session_id=session_id,
                        run_id=paused_run_id,
                        project_id=request.project_id,
                        mode=request.mode,
                        phase="standard",
                        permission_mode=request.permission_mode,
                        enable_mcp=request.enable_mcp,
                        cleaned_message=cleaned_message,
                        top_k=request.top_k,
                        use_rerank=request.use_rerank,
                        rewrite_query=request.rewrite_query,
                        invocations=resolved_invocations,
                        effective_filters=effective_filters,
                        ledger=ledger,
                    )
                    names = ", ".join(p.tool_name for p in pending) or "requested tool"
                    paused_response = VectorAgentChatResponse(
                        status="awaiting_approval",
                        session_id=session_id,
                        run_id=paused_run_id,
                        mode=request.mode,
                        permission_mode=request.permission_mode,
                        invocations=resolved_invocations,
                        answer=f"Awaiting user approval before executing: {names}.",
                        evidences=ledger.evidences,
                        sql_receipts=ledger.sql_receipts,
                        steps=ledger.steps,
                        pending_approvals=pending,
                        artifacts_written=ledger.artifacts_written,
                        usage=usage,
                        warnings=[*ledger.warnings, "awaiting_approval"],
                    )
                    yield _sse(
                        "approval_required",
                        {
                            "session_id": session_id,
                            "run_id": paused_response.run_id,
                            "permission_mode": request.permission_mode,
                            "invocations": resolved_invocations.model_dump(mode="json"),
                            "pending_approvals": [p.model_dump(mode="json") for p in pending],
                        },
                    )
                    yield _sse("final", paused_response.model_dump(mode="json"))
                    return

                draft = "".join(chunks)
                if stream.previewing:
                    yield _sse("verifying", {})
                full_answer, grounding_usage = await self._ground_turn(
                    user_id,
                    cleaned_message,
                    draft,
                    ledger,
                    strict_citations=request.strict_citations,
                    turn_budget=turn_budget,
                    filters=effective_filters,
                    top_k=request.top_k,
                    use_rerank=request.use_rerank,
                )
                usage = add_usage(usage, grounding_usage)
                if ledger.evidences or ledger.sql_receipts:
                    yield _sse(
                        "evidences",
                        {
                            "evidences": [
                                item.model_dump(mode="json") for item in ledger.evidences
                            ],
                            "sql_receipts": [
                                item.model_dump(mode="json") for item in ledger.sql_receipts
                            ],
                        },
                    )

                status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                    full_answer, ledger, strict_citations=request.strict_citations
                )
                mem_job_id = await self._maybe_enqueue_memory(
                    user_id, session_id, request, full_answer
                )
                await self._save_run_display(
                    user_id=user_id,
                    session_id=session_id,
                    run_id=run_id,
                    project_id=request.project_id,
                    user_message=request.message.strip(),
                    answer=full_answer,
                    evidences=ledger.evidences,
                    citations=citations,
                )
                final_response = VectorAgentChatResponse(
                    status=status,
                    session_id=session_id,
                    run_id=run_id,
                    mode=request.mode,
                    permission_mode=request.permission_mode,
                    invocations=resolved_invocations,
                    answer=full_answer,
                    citations=citations,
                    invalid_citations=invalid,
                    sql_citations=sql_cites,
                    evidences=ledger.evidences,
                    sql_receipts=ledger.sql_receipts,
                    steps=ledger.steps,
                    artifacts_written=ledger.artifacts_written,
                    memory_job_id=mem_job_id,
                    usage=usage,
                    warnings=warnings,
                )
                await self._record_agent_trace(
                    user_id=user_id,
                    kind="agent_stream",
                    request=request,
                    response=final_response,
                    latency_ms=round(1000 * (perf_counter() - started)),
                )
                if remaining := stream.finish(draft, full_answer):
                    yield _sse("delta", {"text": remaining})
                yield _sse("final", final_response.model_dump(mode="json"))

    async def continue_run(
        self, user_id: str, run_id: str, request: VectorAgentContinueRequest
    ) -> VectorAgentChatResponse:
        """用用户提交的工具审批决定恢复暂停的 Agno 运行。"""
        model_override = await self.resolve_user_model(user_id)
        if not self.llm_enabled and model_override is None:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
        if (
            not request.strict_citations
            and getattr(self._platform.rag, "fact_model", None) is not None
        ):
            request = request.model_copy(update={"strict_citations": True})
        model_token = _active_user_model.set(model_override)
        try:
            return await self._continue_run_inner(user_id, run_id, request)
        finally:
            _active_user_model.reset(model_token)

    async def _continue_run_inner(
        self, user_id: str, run_id: str, request: VectorAgentContinueRequest
    ) -> VectorAgentChatResponse:

        started = perf_counter()
        async with locked_session(
            self._platform.engine, "agent_session", user_id, request.session_id
        ):
            session = await self.db.get_session(
                session_id=request.session_id,
                session_type=SessionType.AGENT,
                user_id=user_id,
                deserialize=True,
            )
            if session is None or getattr(session, "user_id", None) != user_id:
                raise not_found()

            runs = getattr(session, "runs", None) or []
            paused_run = next((r for r in runs if getattr(r, "run_id", None) == run_id), None)
            if paused_run is None:
                raise not_found()
            if not getattr(paused_run, "is_paused", False):
                raise VectorError("run_not_paused", "This Agent run is not awaiting approval", 409)

            sdata = getattr(session, "session_data", None) or {}
            saved_ctx = (
                (sdata.get("run_contexts") or {}).get(run_id) if isinstance(sdata, dict) else None
            )
            saved_ctx = saved_ctx if isinstance(saved_ctx, dict) else {}

            resolved_invocations: VectorResolvedInvocations | None = None
            if isinstance(saved_ctx.get("invocations"), dict):
                resolved_invocations = VectorResolvedInvocations.model_validate(
                    saved_ctx["invocations"]
                )
            effective_filters: VectorSearchFilters | None = None
            if isinstance(saved_ctx.get("filters"), dict):
                effective_filters = VectorSearchFilters.model_validate(saved_ctx["filters"])
            allowed_db_ids = (
                set(resolved_invocations.selected_db_connection_ids)
                if resolved_invocations and resolved_invocations.selected_db_connection_ids
                else None
            )
            selected_mcp_servers = (
                list(resolved_invocations.selected_mcp_servers)
                if resolved_invocations and resolved_invocations.selected_mcp_servers
                else None
            )
            saved_mode = saved_ctx.get("mode") or "auto"
            saved_phase = saved_ctx.get("phase") or ("goal" if saved_mode == "goal" else "standard")
            saved_execute_plan = bool(saved_ctx.get("execute_plan", False))
            saved_cleaned_message = str(saved_ctx.get("cleaned_message") or "")
            saved_plan_steps = [
                VectorPlanStep.model_validate(p)
                for p in (saved_ctx.get("plan") or [])
                if isinstance(p, dict)
            ]
            saved_top_k = int(saved_ctx.get("top_k") or DEFAULT_TOP_K)
            saved_use_rerank = bool(saved_ctx.get("use_rerank", DEFAULT_USE_RERANK))
            saved_rewrite = bool(saved_ctx.get("rewrite_query") or False)
            effective_permission_mode: VectorPermissionMode = (
                request.permission_mode or saved_ctx.get("permission_mode") or "auto"
            )

            extra_instructions: list[str] = []
            if resolved_invocations and resolved_invocations.selected_skills:
                loaded_skills, _ = load_skill_instructions(
                    self._platform.settings, resolved_invocations.selected_skills
                )
                for sname, sbody in loaded_skills:
                    extra_instructions.append(
                        f"[Explicitly Invoked Vector Skill: /{sname}]\n"
                        f"Follow this skill procedure strictly for the current turn:\n{sbody}"
                    )
            if allowed_db_ids:
                extra_instructions.append(
                    "External SQL tools remain scoped by @db to the user-selected database "
                    f"connection(s): {', '.join(str(x) for x in allowed_db_ids)}."
                )

            decision_map = {d.tool_call_id: d for d in request.decisions}
            requirements = list(
                getattr(paused_run, "active_requirements", None)
                or getattr(paused_run, "requirements", None)
                or []
            )
            for req in requirements:
                te = getattr(req, "tool_execution", None)
                tcall_id = str(getattr(te, "tool_call_id", "") or "") if te else ""
                decision = decision_map.get(tcall_id)
                if decision is None and len(requirements) == 1 and len(request.decisions) == 1:
                    decision = request.decisions[0]
                if decision is not None:
                    if decision.approved:
                        req.confirm()
                    else:
                        req.reject(note=decision.note or "Rejected by user")

            turn_budget = self._new_turn_budget()
            enable_mcp = (
                request.enable_mcp
                if request.enable_mcp is not None
                else saved_ctx.get("enable_mcp") is True
            )
            async with open_mcp_toolkits(
                self._platform.settings,
                enabled=enable_mcp or bool(selected_mcp_servers),
                server_names=selected_mcp_servers,
            ) as (
                mcp_toolkits,
                mcp_warnings,
            ):
                ledger = VectorTurnLedger(warnings=list(mcp_warnings))
                ledger.fact_checked = saved_ctx.get("fact_checked") is True
                # 恢复之前已记录的产物、工具步骤、检索证据和 SQL 凭证。
                for art in saved_ctx.get("artifacts_written") or []:
                    ledger.record_artifact(str(art))
                for raw_step in saved_ctx.get("steps") or []:
                    if isinstance(raw_step, dict):
                        ledger.record_step(VectorAgentToolStep.model_validate(raw_step))
                for raw_ev in saved_ctx.get("evidences") or []:
                    if isinstance(raw_ev, dict):
                        ledger.evidences.append(VectorEvidence.model_validate(raw_ev))
                for raw_rcpt in saved_ctx.get("sql_receipts") or []:
                    if isinstance(raw_rcpt, dict):
                        ledger.sql_receipts.append(VectorSQLReceipt.model_validate(raw_rcpt))

                tools = build_vector_tools(
                    self._platform,
                    user_id,
                    ledger,
                    default_top_k=saved_top_k,
                    default_use_rerank=saved_use_rerank,
                    default_rewrite=saved_rewrite,
                    default_filters=effective_filters,
                    read_only=(saved_phase == "plan_planning"),
                    enable_subagents=(
                        False
                        if saved_phase == "plan_planning"
                        else (
                            request.enable_subagents
                            or bool(resolved_invocations and resolved_invocations.target_subagent)
                        )
                    ),
                    turn_budget=turn_budget,
                    allowed_db_connection_ids=allowed_db_ids,
                )
                agent = self._build_agent(
                    user_id,
                    request.session_id,
                    [*tools, *mcp_toolkits],
                    enable_memory=request.enable_memory,
                    async_memory=request.async_memory,
                    extra_instructions=extra_instructions or None,
                    turn_budget=turn_budget,
                    permission_mode=effective_permission_mode,
                    enable_guardrails=False,
                    strict_citations=request.strict_citations,
                )
                try:
                    async with asyncio.timeout(turn_budget.remaining_seconds()):
                        output = await agent.acontinue_run(
                            run_id=run_id,
                            requirements=requirements,
                            user_id=user_id,
                            session_id=request.session_id,
                            stream=False,
                        )
                    turn_budget.raise_if_exceeded()
                except VectorError:
                    raise
                except TimeoutError:
                    raise _TurnBudgetExceeded(
                        "agent_turn_timeout",
                        "Vector Agent turn exceeded maximum execution time",
                        504,
                    ) from None
                except Exception:
                    turn_budget.raise_if_exceeded()
                    raise VectorError(
                        "agent_execution_failed",
                        "Vector Agent could not resume paused run",
                        503,
                    ) from None

                out_run_id = getattr(output, "run_id", run_id)
                if getattr(output, "status", None) == RunStatus.error:
                    raise turn_budget.provider_error()

                if getattr(output, "is_paused", False):
                    pending = self._extract_pending_approvals(output)
                    await self._save_run_context(
                        user_id=user_id,
                        session_id=request.session_id,
                        run_id=out_run_id,
                        mode=saved_mode,
                        phase=saved_phase,
                        permission_mode=effective_permission_mode,
                        enable_mcp=enable_mcp,
                        execute_plan=saved_execute_plan,
                        cleaned_message=saved_cleaned_message,
                        plan_steps=saved_plan_steps,
                        top_k=saved_top_k,
                        use_rerank=saved_use_rerank,
                        rewrite_query=saved_rewrite,
                        invocations=resolved_invocations,
                        effective_filters=effective_filters,
                        ledger=ledger,
                    )
                    names = ", ".join(p.tool_name for p in pending) or "requested tool"
                    paused_res = VectorAgentChatResponse(
                        status="awaiting_approval",
                        session_id=request.session_id,
                        run_id=out_run_id,
                        mode=saved_mode,
                        permission_mode=effective_permission_mode,
                        invocations=resolved_invocations,
                        answer=f"Awaiting user approval before executing: {names}.",
                        evidences=ledger.evidences,
                        sql_receipts=ledger.sql_receipts,
                        steps=ledger.steps,
                        plan=saved_plan_steps,
                        pending_approvals=pending,
                        artifacts_written=ledger.artifacts_written,
                        usage=_extract_usage(getattr(output, "metrics", None)),
                        warnings=[*ledger.warnings, "awaiting_approval"],
                    )
                    await sync_agent_task_result(
                        self._platform, user_id, run_id, paused_res.model_dump(mode="json")
                    )
                    return paused_res

                raw_text = (
                    output.content if isinstance(output.content, str) else str(output.content or "")
                )
                usage = _extract_usage(getattr(output, "metrics", None))

                # 恢复后的规划阶段完成。保存计划，再决定是否进入执行阶段。
                if saved_phase == "plan_planning":
                    plan_text = raw_text
                    plan_steps = _parse_plan_steps(plan_text)
                    plan_path = f"plans/plan-{request.session_id[:16]}.md"
                    write_workspace_artifact(
                        self._platform,
                        user_id,
                        path=plan_path,
                        content=f"# Vector Execution Plan ({request.session_id})\n\n"
                        f"**Request**: {saved_cleaned_message}\n\n"
                        f"{plan_text.strip()}\n",
                    )
                    ledger.record_artifact(plan_path)
                    if not saved_execute_plan:
                        _, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                            plan_text, ledger, strict_citations=False
                        )
                        res = VectorAgentChatResponse(
                            status="planned",
                            session_id=request.session_id,
                            run_id=out_run_id,
                            mode="plan",
                            permission_mode=effective_permission_mode,
                            invocations=resolved_invocations,
                            answer=plan_text,
                            citations=citations,
                            invalid_citations=invalid,
                            sql_citations=sql_cites,
                            evidences=ledger.evidences,
                            sql_receipts=ledger.sql_receipts,
                            steps=ledger.steps,
                            plan=plan_steps,
                            iterations=1,
                            artifacts_written=ledger.artifacts_written,
                            usage=usage,
                            warnings=warnings,
                        )
                        await sync_agent_task_result(
                            self._platform, user_id, run_id, res.model_dump(mode="json")
                        )
                        return res

                    # 按本轮实际生效的权限执行已经批准的计划。
                    exec_tools = build_vector_tools(
                        self._platform,
                        user_id,
                        ledger,
                        default_top_k=saved_top_k,
                        default_use_rerank=saved_use_rerank,
                        default_rewrite=saved_rewrite,
                        default_filters=effective_filters,
                        read_only=False,
                        enable_subagents=(
                            request.enable_subagents
                            or bool(resolved_invocations and resolved_invocations.target_subagent)
                        ),
                        turn_budget=turn_budget,
                        allowed_db_connection_ids=allowed_db_ids,
                    )
                    executor = self._build_agent(
                        user_id,
                        request.session_id,
                        [*exec_tools, *mcp_toolkits],
                        enable_memory=request.enable_memory,
                        async_memory=request.async_memory,
                        tool_call_limit=10,
                        extra_instructions=extra_instructions or None,
                        turn_budget=turn_budget,
                        permission_mode=effective_permission_mode,
                        enable_guardrails=False,
                        strict_citations=request.strict_citations,
                    )
                    exec_prompt = (
                        f"Execute this approved plan completely for the user's request.\n\n"
                        f"Original request: {saved_cleaned_message}\n\n"
                        f"Approved plan:\n{plan_text}\n\n"
                        "Cite every retrieved fact with [ref:E#] and SQL metric with [sql:Q#]."
                    )
                    try:
                        async with asyncio.timeout(turn_budget.remaining_seconds()):
                            exec_out = await executor.arun(
                                exec_prompt,
                                user_id=user_id,
                                session_id=request.session_id,
                                stream=False,
                            )
                        turn_budget.raise_if_exceeded()
                    except VectorError:
                        raise
                    except TimeoutError:
                        raise _TurnBudgetExceeded(
                            "agent_turn_timeout",
                            "Vector Agent turn exceeded maximum execution time",
                            504,
                        ) from None
                    except Exception:
                        turn_budget.raise_if_exceeded()
                        raise VectorError(
                            "agent_execution_failed",
                            "Vector Agent could not execute the approved plan",
                            503,
                        ) from None

                    usage = add_usage(usage, _extract_usage(getattr(exec_out, "metrics", None)))
                    exec_run_id = getattr(exec_out, "run_id", out_run_id)
                    if getattr(exec_out, "is_paused", False):
                        exec_pending = self._extract_pending_approvals(exec_out)
                        await self._save_run_context(
                            user_id=user_id,
                            session_id=request.session_id,
                            run_id=exec_run_id,
                            mode="plan",
                            phase="plan_execution",
                            permission_mode=effective_permission_mode,
                            enable_mcp=enable_mcp,
                            execute_plan=True,
                            cleaned_message=saved_cleaned_message,
                            plan_steps=plan_steps,
                            top_k=saved_top_k,
                            use_rerank=saved_use_rerank,
                            rewrite_query=saved_rewrite,
                            invocations=resolved_invocations,
                            effective_filters=effective_filters,
                            ledger=ledger,
                        )
                        names = ", ".join(p.tool_name for p in exec_pending) or "requested tool"
                        paused_exec = VectorAgentChatResponse(
                            status="awaiting_approval",
                            session_id=request.session_id,
                            run_id=exec_run_id,
                            mode="plan",
                            permission_mode=effective_permission_mode,
                            invocations=resolved_invocations,
                            answer=f"Awaiting user approval before executing: {names}.",
                            evidences=ledger.evidences,
                            sql_receipts=ledger.sql_receipts,
                            steps=ledger.steps,
                            plan=plan_steps,
                            pending_approvals=exec_pending,
                            iterations=2,
                            artifacts_written=ledger.artifacts_written,
                            usage=usage,
                            warnings=[*ledger.warnings, "awaiting_approval"],
                        )
                        await sync_agent_task_result(
                            self._platform, user_id, run_id, paused_exec.model_dump(mode="json")
                        )
                        return paused_exec

                    raw_text = (
                        exec_out.content
                        if isinstance(exec_out.content, str)
                        else str(exec_out.content or "")
                    )
                    out_run_id = exec_run_id
                    saved_plan_steps = plan_steps
                    saved_phase = "plan_execution"

                # 审批恢复后的最终回答沿用当时保存的知识库范围。
                marked_done = GOAL_COMPLETE_MARKER in raw_text
                answer_text = (
                    raw_text.replace(GOAL_COMPLETE_MARKER, "").strip()
                    if saved_mode == "goal"
                    else raw_text
                )
                if saved_cleaned_message:
                    answer_text, grounding_usage = await self._ground_turn(
                        user_id,
                        saved_cleaned_message,
                        answer_text,
                        ledger,
                        strict_citations=request.strict_citations,
                        turn_budget=turn_budget,
                        filters=effective_filters,
                        top_k=saved_top_k,
                        use_rerank=saved_use_rerank,
                    )
                    usage = add_usage(usage, grounding_usage)
                status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                    answer_text, ledger, strict_citations=request.strict_citations
                )
                if saved_mode == "goal":
                    if not saved_plan_steps:
                        saved_plan_steps = [
                            VectorPlanStep(
                                step_id="G1",
                                title="Gather grounded facts via RAG, SQL, workspace, web, or subagents",
                                tool_hint="auto",
                                status="done",
                            ),
                            VectorPlanStep(
                                step_id="G2",
                                title="Verify all [ref:E#] / [sql:Q#] citations and produce complete deliverable",
                                tool_hint="auto",
                                status="done"
                                if (marked_done and status == "succeeded" and not invalid)
                                else "in_progress",
                            ),
                        ]
                    elif marked_done and status == "succeeded" and not invalid:
                        for step in saved_plan_steps:
                            step.status = "done"
                    else:
                        saved_plan_steps[0].status = "done"
                        if len(saved_plan_steps) > 1:
                            saved_plan_steps[1].status = "in_progress"
                elif saved_phase == "plan_execution":
                    for step in saved_plan_steps:
                        step.status = "done"

                await self._save_run_display(
                    user_id=user_id,
                    session_id=request.session_id,
                    run_id=out_run_id,
                    user_message=saved_cleaned_message,
                    answer=answer_text,
                    evidences=ledger.evidences,
                    citations=citations,
                )

                res = VectorAgentChatResponse(
                    status=status,
                    session_id=request.session_id,
                    run_id=out_run_id,
                    mode=saved_mode,
                    permission_mode=effective_permission_mode,
                    invocations=resolved_invocations,
                    answer=answer_text,
                    citations=citations,
                    invalid_citations=invalid,
                    sql_citations=sql_cites,
                    evidences=ledger.evidences,
                    sql_receipts=ledger.sql_receipts,
                    steps=ledger.steps,
                    plan=saved_plan_steps,
                    artifacts_written=ledger.artifacts_written,
                    usage=usage,
                    warnings=warnings,
                )
                await sync_agent_task_result(
                    self._platform, user_id, run_id, res.model_dump(mode="json")
                )
                await self._platform.telemetry.record_trace(
                    user_id=user_id,
                    kind="agent_chat",
                    status=res.status,
                    session_id=request.session_id,
                    mode="continue",
                    query=f"continue:{run_id}",
                    answer=res.answer,
                    latency_ms=round(1000 * (perf_counter() - started)),
                    citation_count=len(res.citations) + len(res.sql_citations),
                    invalid_citation_count=len(res.invalid_citations),
                    tool_count=len(res.steps),
                    warnings=res.warnings,
                )
                return res

    @staticmethod
    def _chat_title(message: str) -> str:
        """从首问提取短标题，避免为起名向外部模型再发送一次对话。"""
        prompt = " ".join(message.split())
        topic = re.sub(r"^(?:你好[，,！! ]*|请问|麻烦你|请你|请帮我|帮我|请)+", "", prompt)
        if topic in {"介绍一下自己", "介绍下自己", "你是谁"}:
            return "自我介绍"
        topic = re.sub(r"^(?:查询一下|查一下|介绍一下|分析一下|看一下)", "", topic)
        topic = re.sub(r"(?:是如何收取的|怎么收取|如何收取)[？?]?$", "收取规则", topic)
        topic = re.split(r"[？?！!。；\n]", topic, maxsplit=1)[0].strip(" ，,：:")
        return (topic or prompt)[:32]

    def _session_to_summary(self, item: object) -> VectorAgentSessionSummary:
        sdata = getattr(item, "session_data", None) or {}
        if not isinstance(sdata, dict):
            sdata = {}
        runs = getattr(item, "runs", None) or []
        title = sdata.get("session_name")
        if not title:
            display = sdata.get("run_display") or {}
            # PostgreSQL JSONB 不保留键顺序，以运行顺序定位首条提问。
            for run in runs:
                turn = display.get(getattr(run, "run_id", None))
                if turn and turn.get("user_message"):
                    title = self._chat_title(turn["user_message"])
                    break
            if not title and display:
                title = self._chat_title(next(iter(display.values())).get("user_message", ""))
        return VectorAgentSessionSummary(
            session_id=item.session_id,
            project_id=sdata.get("project_id"),
            pinned=bool(sdata.get("pinned")),
            archived=bool(sdata.get("archived")),
            title=title,
            parent_session_id=sdata.get("parent_session_id"),
            branched_from_run_id=sdata.get("branched_from_run_id"),
            branched_from_run_index=sdata.get("branched_from_run_index"),
            created_at=getattr(item, "created_at", None),
            updated_at=getattr(item, "updated_at", None),
            run_count=len(runs),
        )

    async def _save_run_display(
        self,
        *,
        user_id: str,
        session_id: str,
        run_id: str | None,
        user_message: str,
        answer: str,
        evidences: list[VectorEvidence],
        citations: list,
        project_id: str | None = None,
    ) -> None:
        if not run_id:
            return
        try:
            session = await self.db.get_session(
                session_id=session_id,
                session_type=SessionType.AGENT,
                user_id=user_id,
                deserialize=True,
            )
            if session is None:
                return
            sdata = dict(getattr(session, "session_data", None) or {})
            run_display = dict(sdata.get("run_display") or {})
            run_display[run_id] = {
                "user_message": user_message,
                "answer": answer,
                "evidences": [e.model_dump(mode="json") for e in evidences],
                "citations": [
                    c.model_dump(mode="json") if hasattr(c, "model_dump") else c for c in citations
                ],
            }
            sdata["run_display"] = run_display
            if len(run_display) == 1 and not sdata.get("session_name"):
                sdata["session_name"] = self._chat_title(user_message)
            if project_id:
                sdata.setdefault("project_id", project_id)
            session.session_data = sdata
            await self.db.upsert_session(session)
        except Exception:
            pass

    @staticmethod
    def _strip_internal_context(content: str) -> str:
        for marker in (
            "\n\n[Vector Pre-Retrieved Enterprise Evidence]",
            "\n\n[Vector Available External Databases]",
            "[Vector Pre-Retrieved Enterprise Evidence]",
            "[Vector Available External Databases]",
            "[PREFETCHED_RAG_EVIDENCES]",
        ):
            idx = content.find(marker)
            if idx != -1:
                stripped = content[:idx].strip()
                if stripped:
                    return stripped
        return content

    def _session_to_detail(self, item: object) -> VectorAgentSessionDetail:
        summary = self._session_to_summary(item)
        runs = getattr(item, "runs", None) or []
        sdata = getattr(item, "session_data", None) or {}
        run_display = sdata.get("run_display") if isinstance(sdata, dict) else {}
        if not isinstance(run_display, dict):
            run_display = {}
        run_contexts = sdata.get("run_contexts") if isinstance(sdata, dict) else {}
        if not isinstance(run_contexts, dict):
            run_contexts = {}

        messages: list[VectorAgentSessionMessage] = []
        pending_run_id: str | None = None
        pending_approvals: list[VectorPendingApproval] = []

        for idx, run in enumerate(runs):
            rid = getattr(run, "run_id", None)
            disp = run_display.get(rid) if rid else None
            if not isinstance(disp, dict):
                disp = {}
            rctx = run_contexts.get(rid) if rid else None
            if not isinstance(rctx, dict):
                rctx = {}

            run_evidences = [
                VectorEvidence.model_validate(e)
                for e in (disp.get("evidences") or [])
                if isinstance(e, dict)
            ]
            run_citations = [c for c in (disp.get("citations") or []) if isinstance(c, dict)]
            clean_user = disp.get("user_message") or rctx.get("cleaned_message")

            emitted_user = False
            emitted_assistant = False
            for msg in getattr(run, "messages", None) or []:
                role = getattr(msg, "role", None)
                content = getattr(msg, "content", None)
                if role == "user" and isinstance(content, str) and content.strip():
                    display_user = (
                        clean_user
                        if isinstance(clean_user, str) and clean_user.strip()
                        else self._strip_internal_context(content)
                    )
                    messages.append(
                        VectorAgentSessionMessage(
                            role="user",
                            content=display_user,
                            run_id=rid,
                            run_index=idx,
                            created_at=getattr(msg, "created_at", None),
                        )
                    )
                    emitted_user = True
                elif role == "assistant" and isinstance(content, str) and content.strip():
                    # 同一轮可能有多个工具调用草稿，历史只展示核验后的最终回答。
                    if "answer" in disp and emitted_assistant:
                        continue
                    content = disp.get("answer", content)
                    messages.append(
                        VectorAgentSessionMessage(
                            role="assistant",
                            content=content,
                            run_id=rid,
                            run_index=idx,
                            created_at=getattr(msg, "created_at", None),
                            evidences=run_evidences,
                            citations=run_citations,
                        )
                    )
                    emitted_assistant = True

            if not emitted_user and isinstance(clean_user, str) and clean_user.strip():
                messages.append(
                    VectorAgentSessionMessage(
                        role="user",
                        content=clean_user,
                        run_id=rid,
                        run_index=idx,
                    )
                )

            if getattr(run, "is_paused", False):
                approvals = self._extract_pending_approvals(run)
                pending_run_id = rid
                pending_approvals = approvals
                names = ", ".join(p.tool_name for p in approvals) or "requested tool"
                messages.append(
                    VectorAgentSessionMessage(
                        role="assistant",
                        content=f"Awaiting user approval before executing: {names}.",
                        run_id=rid,
                        run_index=idx,
                        status="awaiting_approval",
                        pending_approvals=approvals,
                        evidences=run_evidences,
                    )
                )
            elif not emitted_assistant:
                fallback_answer = disp.get("answer") or getattr(run, "content", None)
                if isinstance(fallback_answer, str) and fallback_answer.strip():
                    messages.append(
                        VectorAgentSessionMessage(
                            role="assistant",
                            content=fallback_answer,
                            run_id=rid,
                            run_index=idx,
                            evidences=run_evidences,
                            citations=run_citations,
                        )
                    )

        return VectorAgentSessionDetail(
            **summary.model_dump(),
            messages=messages,
            pending_run_id=pending_run_id,
            pending_approvals=pending_approvals,
        )

    async def list_sessions(
        self, user_id: str, *, limit: int = 50, page: int = 1
    ) -> list[VectorAgentSessionSummary]:
        sessions = await self.db.get_sessions(
            session_type=SessionType.AGENT,
            user_id=user_id,
            limit=limit,
            page=page,
            deserialize=True,
        )
        return [self._session_to_summary(item) for item in (sessions or [])]

    async def get_session(self, user_id: str, session_id: str) -> VectorAgentSessionDetail:
        item = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if item is None or getattr(item, "user_id", None) != user_id:
            raise not_found()
        return self._session_to_detail(item)

    async def branch_session(
        self, user_id: str, session_id: str, request: VectorAgentBranchRequest
    ) -> VectorAgentSessionDetail:
        """在当前账户的指定运行位置创建并保存一个会话分支。"""
        source = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if source is None or getattr(source, "user_id", None) != user_id:
            raise not_found()

        runs = list(getattr(source, "runs", None) or [])
        if not runs:
            raise VectorError("empty_session", "Cannot branch a session with no turns yet", 422)

        if request.from_run_id is not None:
            branch_idx = next(
                (
                    i
                    for i, r in enumerate(runs)
                    if getattr(r, "run_id", None) == request.from_run_id
                ),
                None,
            )
            if branch_idx is None:
                raise not_found()
        elif request.from_run_index is not None:
            if request.from_run_index >= len(runs):
                raise VectorError(
                    "invalid_branch_index",
                    f"from_run_index {request.from_run_index} exceeds session run count ({len(runs)})",
                    422,
                )
            branch_idx = request.from_run_index
        else:
            branch_idx = len(runs) - 1

        new_session_id = uuid4().hex
        cloned_runs = copy.deepcopy(runs[: branch_idx + 1])
        for r in cloned_runs:
            if hasattr(r, "session_id"):
                r.session_id = new_session_id

        branch_run_id = getattr(runs[branch_idx], "run_id", None)
        orig_sdata = {
            k: v
            for k, v in (getattr(source, "session_data", None) or {}).items()
            if k not in {"run_contexts", "pinned", "archived"}
        }
        orig_title = orig_sdata.get("session_name") or f"Session {session_id[:8]}"
        new_sdata = {
            **orig_sdata,
            "session_name": (request.title or f"{orig_title} (分支)").strip(),
            "parent_session_id": session_id,
            "branched_from_run_id": branch_run_id,
            "branched_from_run_index": branch_idx,
        }
        now_ts = int(time())
        branched = AgentSession(
            session_id=new_session_id,
            agent_id=getattr(source, "agent_id", None) or AGENT_ID,
            user_id=user_id,
            session_data=new_sdata,
            agent_data=copy.deepcopy(getattr(source, "agent_data", None)),
            metadata=copy.deepcopy(getattr(source, "metadata", None)),
            runs=cloned_runs,
            summary=copy.deepcopy(getattr(source, "summary", None)),
            created_at=now_ts,
            updated_at=now_ts,
        )
        await self.db.upsert_session(branched)
        return self._session_to_detail(branched)

    async def list_branches(
        self, user_id: str, session_id: str, *, limit: int = 500, offset: int = 0
    ) -> list[VectorAgentSessionSummary]:
        """查询当前账户指定会话派生的全部直接分支。"""
        parent = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if parent is None or getattr(parent, "user_id", None) != user_id:
            raise not_found()
        async with self._platform.sessions() as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"""
                            SELECT session_id, session_data, runs, created_at, updated_at
                            FROM {AGENT_DB_SCHEMA}.vector_agent_sessions
                            WHERE user_id = :user_id
                              AND session_type = 'agent'
                              AND session_data ->> 'parent_session_id' = :parent_session_id
                            ORDER BY created_at DESC, session_id DESC
                            LIMIT :limit OFFSET :offset
                            """
                        ),
                        {
                            "user_id": user_id,
                            "parent_session_id": session_id,
                            "limit": limit,
                            "offset": offset,
                        },
                    )
                )
                .mappings()
                .all()
            )
        branches: list[VectorAgentSessionSummary] = []
        for row in rows:
            raw_sdata = row["session_data"]
            if isinstance(raw_sdata, str):
                try:
                    raw_sdata = json.loads(raw_sdata)
                except Exception:
                    raw_sdata = {}
            sdata = raw_sdata if isinstance(raw_sdata, dict) else {}
            raw_runs = row["runs"]
            if isinstance(raw_runs, str):
                try:
                    raw_runs = json.loads(raw_runs)
                except Exception:
                    raw_runs = []
            run_count = len(raw_runs) if isinstance(raw_runs, list) else 0
            branches.append(
                VectorAgentSessionSummary(
                    session_id=str(row["session_id"]),
                    project_id=sdata.get("project_id"),
                    pinned=bool(sdata.get("pinned")),
                    archived=bool(sdata.get("archived")),
                    title=sdata.get("session_name"),
                    parent_session_id=sdata.get("parent_session_id"),
                    branched_from_run_id=sdata.get("branched_from_run_id"),
                    branched_from_run_index=sdata.get("branched_from_run_index"),
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    run_count=run_count,
                )
            )
        return branches

    async def update_session(
        self, user_id: str, session_id: str, patch: VectorSessionPatch
    ) -> VectorAgentSessionSummary:
        """与对话写入共用锁，保留消息、引用及项目归属。"""
        async with locked_session(self._platform.engine, "agent_session", user_id, session_id):
            item = await self.db.get_session(
                session_id=session_id,
                session_type=SessionType.AGENT,
                user_id=user_id,
                deserialize=True,
            )
            if item is None or item.user_id != user_id:
                raise not_found()
            changes = patch.model_dump(exclude_none=True)
            if "title" in changes:
                changes["session_name"] = changes.pop("title")
            item.session_data = {**(item.session_data or {}), **changes}
            await self.db.upsert_session(item)
            return self._session_to_summary(item)

    async def delete_session(self, user_id: str, session_id: str) -> dict:
        async with locked_session(self._platform.engine, "agent_session", user_id, session_id):
            existing = await self.db.get_session(
                session_id=session_id,
                session_type=SessionType.AGENT,
                user_id=user_id,
                deserialize=True,
            )
            if existing is None or getattr(existing, "user_id", None) != user_id:
                raise not_found()
            await self.db.delete_session(session_id=session_id, user_id=user_id)
            return {"session_id": session_id, "status": "deleted"}

    async def list_memories(self, user_id: str, *, limit: int = 50) -> list[VectorAgentMemoryItem]:
        memories = await self.db.get_user_memories(user_id=user_id, limit=limit, deserialize=True)
        return [
            VectorAgentMemoryItem(
                memory_id=item.memory_id or "",
                memory=item.memory,
                topics=list(item.topics or []),
                updated_at=getattr(item, "updated_at", None),
            )
            for item in memories or []
        ]

    async def upsert_memory(
        self, user_id: str, body: VectorAgentMemoryInput
    ) -> VectorAgentMemoryItem:
        entry = UserMemory(
            memory_id=uuid4().hex,
            user_id=user_id,
            agent_id=AGENT_ID,
            memory=body.memory.strip(),
            topics=body.topics,
        )
        saved = await self.db.upsert_user_memory(entry, deserialize=True)
        return VectorAgentMemoryItem(
            memory_id=saved.memory_id or entry.memory_id,
            memory=saved.memory,
            topics=list(saved.topics or []),
            updated_at=getattr(saved, "updated_at", None),
        )

    async def delete_memory(self, user_id: str, memory_id: str) -> dict:
        existing = await self.db.get_user_memory(
            memory_id=memory_id, user_id=user_id, deserialize=True
        )
        if existing is None:
            raise not_found()
        await self.db.delete_user_memory(memory_id=memory_id, user_id=user_id)
        return {"memory_id": memory_id, "status": "deleted"}
