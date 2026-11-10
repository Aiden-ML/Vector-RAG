"""Agno-backed Vector Agent service with Skills, MCP, Subagents, Plan/Goal modes, and PG queues."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID, uuid4

import agno
from agno.agent import Agent
from agno.db.base import SessionType
from agno.db.postgres import AsyncPostgresDb
from agno.db.schemas.memory import UserMemory
from agno.models.openai import OpenAILike
from agno.run.agent import RunEvent
from openai import AsyncOpenAI

from ..core.errors import VectorError, not_found
from ..platform import Platform
from ..rag.citations import VectorCitationVerifier
from ..rag.contracts import VectorTokenUsage
from .contracts import (
    VectorAgentCapabilitiesResponse,
    VectorAgentChatRequest,
    VectorAgentChatResponse,
    VectorAgentMemoryInput,
    VectorAgentMemoryItem,
    VectorAgentSessionDetail,
    VectorAgentSessionMessage,
    VectorAgentSessionSummary,
    VectorAgentSkillItem,
    VectorMCPServerSummary,
    VectorPlanStep,
)
from .mcp_bridge import open_mcp_toolkits, summarize_mcp_servers
from .memory_queue import enqueue_memory_extraction
from .skills_loader import list_vector_skills_metadata, load_vector_skills
from .tools import SUBAGENT_ROLES, VectorTurnLedger, build_vector_tools
from .workspace import write_workspace_artifact

AGENT_DB_SCHEMA = "vector_agent"
AGENT_ID = "vector-assistant"
SQL_CITATION_PATTERN = re.compile(r"\[sql:\s*(Q\d+)\]", re.IGNORECASE)
PLAN_LINE_PATTERN = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+?)\s*$")
GOAL_COMPLETE_MARKER = "[GOAL_COMPLETE]"


class _TurnBudgetExceeded(VectorError):
    """Raised when an Agent turn exceeds its configured model-call or wall-clock budget."""


@dataclass
class _TurnBudget:
    """Mutable per-turn model iteration and timeout budget shared across retries/deepcopies."""

    max_calls: int
    deadline: float
    calls: int = 0
    exceeded_code: str | None = None
    exceeded_message: str | None = None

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
    """Preserve Vector's shared AsyncOpenAI/httpx pool and enforce per-turn model call budgets."""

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
        return await super().ainvoke(*args, **kwargs)

    async def ainvoke_stream(self, *args, **kwargs):
        if self.turn_budget is not None:
            self.turn_budget.consume()
        async for chunk in super().ainvoke_stream(*args, **kwargs):
            if self.turn_budget is not None and perf_counter() > self.turn_budget.deadline:
                self.turn_budget.exceeded_code = "agent_turn_timeout"
                self.turn_budget.exceeded_message = (
                    "Vector Agent turn exceeded maximum execution time"
                )
                raise _TurnBudgetExceeded(
                    self.turn_budget.exceeded_code,
                    self.turn_budget.exceeded_message,
                    504,
                )
            yield chunk


VECTOR_AGENT_INSTRUCTIONS = [
    "You are Vector, an enterprise knowledge, codebase, workspace, and database assistant.",
    "Use vector_search_knowledge to retrieve grounded excerpts from internal documents, code, and synced tables.",
    "Use vector_list_db_connections, vector_get_db_schema, and vector_query_database when answering structured metrics or live database questions.",
    "Use vector_list_workspace_files, vector_read_workspace_file, and vector_write_workspace_file to browse project trees and save Markdown reports or scripts into the user's artifacts sandbox.",
    "Use vector_fetch_webpage for external http(s) documentation links and vector_delegate_subagent for multi-step specialist delegation.",
    "Always cite knowledge-base facts inline with exact [ref:E1], [ref:E2] tags returned by vector_search_knowledge.",
    "Always cite live SQL results inline with exact [sql:Q1], [sql:Q2] tags returned by vector_query_database.",
    "Never fabricate evidence IDs, file paths, line numbers, or SQL results.",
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


def _merge_usage(a: VectorTokenUsage, b: VectorTokenUsage) -> VectorTokenUsage:
    def _add(x: int | None, y: int | None) -> int | None:
        if x is None and y is None:
            return None
        return (x or 0) + (y or 0)

    return VectorTokenUsage(
        prompt_tokens=_add(a.prompt_tokens, b.prompt_tokens),
        completion_tokens=_add(a.completion_tokens, b.completion_tokens),
        total_tokens=_add(a.total_tokens, b.total_tokens),
    )


def _parse_plan_steps(plan_text: str) -> list[VectorPlanStep]:
    """Extract structured checklist steps from a numbered/bulleted plan response."""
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
    """Verify both RAG [ref:E#] and SQL [sql:Q#] citations against the turn ledger."""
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
    status = "succeeded"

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
    """Manage stateful Vector Agent turns, Skills, MCP, Subagents, Plan/Goal loops, and PG queues."""

    def __init__(self, platform: Platform):
        self._platform = platform
        self.db = AsyncPostgresDb(
            id="vector-agent-db",
            db_engine=platform.engine,
            db_schema=AGENT_DB_SCHEMA,
            session_table="vector_agent_sessions",
            memory_table="vector_agent_memories",
            create_schema=True,
        )
        self._skills = load_vector_skills(platform.settings)

    @property
    def llm_enabled(self) -> bool:
        settings = self._platform.settings
        return bool(settings.llm_base_url and settings.llm_api_key)

    def _new_turn_budget(self, *, max_calls: int | None = None) -> _TurnBudget:
        settings = self._platform.settings
        return _TurnBudget(
            max_calls=max_calls if max_calls is not None else settings.agent_max_model_calls,
            deadline=perf_counter() + settings.agent_turn_timeout_seconds,
        )

    def _build_model(self, *, turn_budget: _TurnBudget | None = None) -> OpenAILike:
        settings = self._platform.settings
        if not settings.llm_base_url or not settings.llm_api_key:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
        api_key = settings.llm_api_key.get_secret_value()
        async_client = AsyncOpenAI(
            api_key=api_key,
            base_url=settings.llm_base_url.rstrip("/"),
            http_client=self._platform.http,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
        model = _VectorOpenAILike(
            id=settings.llm_model,
            name="VectorLLM",
            provider="VectorOpenAILike",
            api_key=api_key,
            base_url=settings.llm_base_url.rstrip("/"),
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            http_client=self._platform.http,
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
    ) -> Agent:
        instructions = [*VECTOR_AGENT_INSTRUCTIONS, *(extra_instructions or [])]
        return Agent(
            id=AGENT_ID,
            name="Vector Assistant",
            model=self._build_model(turn_budget=turn_budget),
            db=self.db,
            user_id=user_id,
            session_id=session_id,
            tools=tools,
            skills=self._skills,
            instructions=instructions,
            add_history_to_context=True,
            num_history_runs=6,
            enable_agentic_memory=enable_memory and not async_memory,
            add_memories_to_context=enable_memory,
            tool_call_limit=tool_call_limit,
            markdown=True,
            telemetry=False,
        )

    def list_skills(self) -> list[VectorAgentSkillItem]:
        return [
            VectorAgentSkillItem(**item)
            for item in list_vector_skills_metadata(self._platform.settings)
        ]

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
            modes=["auto", "rag_first", "sql_first", "plan", "goal"],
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

    async def _run_plan_phase(
        self,
        user_id: str,
        session_id: str,
        request: VectorAgentChatRequest,
        ledger: VectorTurnLedger,
        *,
        turn_budget: _TurnBudget | None = None,
    ) -> tuple[str, list[VectorPlanStep], VectorTokenUsage, str | None]:
        """Run a read-only planning pass and persist the plan Markdown artifact."""
        ro_tools = build_vector_tools(
            self._platform,
            user_id,
            ledger,
            default_top_k=request.top_k,
            default_use_rerank=request.use_rerank,
            default_rewrite=request.rewrite_query,
            default_filters=request.filters,
            read_only=True,
            enable_subagents=False,
        )
        planner = self._build_agent(
            user_id,
            session_id,
            ro_tools,
            enable_memory=request.enable_memory,
            async_memory=True,
            tool_call_limit=4,
            turn_budget=turn_budget,
            extra_instructions=[
                "You are currently in READ-ONLY PLAN MODE.",
                "Inspect available knowledge, database schemas, or workspace files as needed, "
                "then output a concise, numbered step-by-step execution plan (1., 2., 3., ...).",
                "Do NOT modify files or assume unverified query results.",
            ],
        )
        plan_prompt = (
            f"Create an actionable numbered execution plan for the following request:\n\n"
            f"{request.message.strip()}"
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
        plan_text = output.content if isinstance(output.content, str) else str(output.content or "")
        steps = _parse_plan_steps(plan_text)
        plan_path = f"plans/plan-{session_id[:16]}.md"
        write_workspace_artifact(
            self._platform,
            user_id,
            path=plan_path,
            content=f"# Vector Execution Plan ({session_id})\n\n"
            f"**Request**: {request.message.strip()}\n\n"
            f"{plan_text.strip()}\n",
        )
        ledger.record_artifact(plan_path)
        return (
            plan_text,
            steps,
            _extract_usage(getattr(output, "metrics", None)),
            getattr(output, "run_id", None),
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
            default_filters=request.filters,
            read_only=False,
            enable_subagents=request.enable_subagents,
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
        )

        prompt = request.message.strip()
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
        """Execute one synchronous Vector Agent turn (auto / rag_first / sql_first / plan / goal)."""
        started = perf_counter()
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
        if not self.llm_enabled:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

        session_id = request.session_id or uuid4().hex
        turn_budget = self._new_turn_budget()

        async with open_mcp_toolkits(self._platform.settings, enabled=request.enable_mcp) as (
            mcp_toolkits,
            mcp_warnings,
        ):
            if request.mode == "plan":
                ledger = VectorTurnLedger(warnings=list(mcp_warnings))
                try:
                    plan_text, plan_steps, usage, run_id = await self._run_plan_phase(
                        user_id, session_id, request, ledger, turn_budget=turn_budget
                    )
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

                # Execute approved plan
                exec_tools = build_vector_tools(
                    self._platform,
                    user_id,
                    ledger,
                    default_top_k=request.top_k,
                    default_use_rerank=request.use_rerank,
                    default_rewrite=request.rewrite_query,
                    default_filters=request.filters,
                    enable_subagents=request.enable_subagents,
                )
                executor = self._build_agent(
                    user_id,
                    session_id,
                    [*exec_tools, *mcp_toolkits],
                    enable_memory=request.enable_memory,
                    async_memory=request.async_memory,
                    tool_call_limit=10,
                    turn_budget=turn_budget,
                )
                exec_prompt = (
                    f"Execute this approved plan completely for the user's request.\n\n"
                    f"Original request: {request.message.strip()}\n\n"
                    f"Approved plan:\n{plan_text}\n\n"
                    "Cite every retrieved fact with [ref:E#] and SQL metric with [sql:Q#]."
                )
                try:
                    async with asyncio.timeout(turn_budget.remaining_seconds()):
                        out = await executor.arun(
                            exec_prompt, user_id=user_id, session_id=session_id, stream=False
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
                answer_text = (
                    out.content if isinstance(out.content, str) else str(out.content or "")
                )
                usage = _merge_usage(usage, _extract_usage(getattr(out, "metrics", None)))
                for step in plan_steps:
                    step.status = "done"
                status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                    answer_text, ledger, strict_citations=request.strict_citations
                )
                mem_job_id = await self._maybe_enqueue_memory(
                    user_id, session_id, request, answer_text
                )
                return VectorAgentChatResponse(
                    status=status,
                    session_id=session_id,
                    run_id=getattr(out, "run_id", run_id),
                    mode="plan",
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
                    default_filters=request.filters,
                    enable_subagents=request.enable_subagents,
                )
                goal_agent = self._build_agent(
                    user_id,
                    session_id,
                    [*goal_tools, *mcp_toolkits],
                    enable_memory=request.enable_memory,
                    async_memory=request.async_memory,
                    tool_call_limit=12,
                    turn_budget=turn_budget,
                    extra_instructions=[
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
                    f"Goal to achieve completely:\n{request.message.strip()}\n\n"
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
                    total_usage = _merge_usage(
                        total_usage, _extract_usage(getattr(out, "metrics", None))
                    )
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
                            warnings.append("goal_iteration_budget_reached")

                mem_job_id = await self._maybe_enqueue_memory(
                    user_id, session_id, request, answer_text
                )
                return VectorAgentChatResponse(
                    status=status,
                    session_id=session_id,
                    run_id=run_id,
                    mode="goal",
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

            # Standard auto / rag_first / sql_first
            agent, ledger, session_id, prompt = await self._prepare_turn(
                user_id, request, mcp_toolkits=mcp_toolkits, turn_budget=turn_budget
            )
            ledger.warnings.extend(mcp_warnings)
            try:
                async with asyncio.timeout(turn_budget.remaining_seconds()):
                    output = await agent.arun(
                        prompt, user_id=user_id, session_id=session_id, stream=False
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
                    "agent_execution_failed", "Vector Agent could not complete the request", 503
                ) from None

            answer_text = (
                output.content if isinstance(output.content, str) else str(output.content or "")
            )
            status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                answer_text, ledger, strict_citations=request.strict_citations
            )
            mem_job_id = await self._maybe_enqueue_memory(user_id, session_id, request, answer_text)
            return VectorAgentChatResponse(
                status=status,
                session_id=session_id,
                run_id=getattr(output, "run_id", None),
                mode=request.mode,
                answer=answer_text,
                citations=citations,
                invalid_citations=invalid,
                sql_citations=sql_cites,
                evidences=ledger.evidences,
                sql_receipts=ledger.sql_receipts,
                steps=ledger.steps,
                artifacts_written=ledger.artifacts_written,
                memory_job_id=mem_job_id,
                usage=_extract_usage(getattr(output, "metrics", None)),
                warnings=warnings,
            )

    async def stream_chat(
        self, user_id: str, request: VectorAgentChatRequest
    ) -> AsyncIterator[str]:
        """Stream Vector Agent tool steps, answer deltas, and final verified citations over SSE."""
        if not self.llm_enabled:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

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
            if res.answer:
                yield _sse("delta", {"text": res.answer})
            yield _sse("final", res.model_dump(mode="json"))
            return

        started = perf_counter()
        turn_budget = self._new_turn_budget()
        async with open_mcp_toolkits(self._platform.settings, enabled=request.enable_mcp) as (
            mcp_toolkits,
            mcp_warnings,
        ):
            agent, ledger, session_id, prompt = await self._prepare_turn(
                user_id, request, mcp_toolkits=mcp_toolkits, turn_budget=turn_budget
            )
            ledger.warnings.extend(mcp_warnings)
            emitted_steps = 0
            for step in ledger.steps:
                yield _sse("step", step.model_dump(mode="json"))
                emitted_steps += 1

            chunks: list[str] = []
            run_id: str | None = None
            usage = VectorTokenUsage()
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
                        if ev_name == RunEvent.run_content.value:
                            piece = getattr(event, "content", None)
                            if isinstance(piece, str) and piece:
                                chunks.append(piece)
                                yield _sse("delta", {"text": piece})
                        elif ev_name in {
                            RunEvent.tool_call_completed.value,
                            RunEvent.tool_call_error.value,
                        }:
                            while emitted_steps < len(ledger.steps):
                                yield _sse(
                                    "step", ledger.steps[emitted_steps].model_dump(mode="json")
                                )
                                emitted_steps += 1
                        elif ev_name == RunEvent.run_completed.value:
                            usage = _extract_usage(getattr(event, "metrics", None))
                            if not chunks and isinstance(getattr(event, "content", None), str):
                                chunks.append(event.content)
                                yield _sse("delta", {"text": event.content})
                        elif ev_name == RunEvent.run_error.value:
                            turn_budget.raise_if_exceeded()
                            yield _sse(
                                "error",
                                {
                                    "code": "agent_execution_failed",
                                    "message": "Vector Agent stream failed",
                                },
                            )
                            return
                turn_budget.raise_if_exceeded()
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

            if ledger.evidences or ledger.sql_receipts:
                yield _sse(
                    "evidences",
                    {
                        "evidences": [item.model_dump(mode="json") for item in ledger.evidences],
                        "sql_receipts": [
                            item.model_dump(mode="json") for item in ledger.sql_receipts
                        ],
                    },
                )

            full_answer = "".join(chunks)
            status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
                full_answer, ledger, strict_citations=request.strict_citations
            )
            mem_job_id = await self._maybe_enqueue_memory(user_id, session_id, request, full_answer)
            final_response = VectorAgentChatResponse(
                status=status,
                session_id=session_id,
                run_id=run_id,
                mode=request.mode,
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
            yield _sse("final", final_response.model_dump(mode="json"))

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
        results: list[VectorAgentSessionSummary] = []
        for item in sessions or []:
            sdata = getattr(item, "session_data", None) or {}
            runs = getattr(item, "runs", None) or []
            results.append(
                VectorAgentSessionSummary(
                    session_id=item.session_id,
                    title=sdata.get("session_name") if isinstance(sdata, dict) else None,
                    created_at=getattr(item, "created_at", None),
                    updated_at=getattr(item, "updated_at", None),
                    run_count=len(runs),
                )
            )
        return results

    async def get_session(self, user_id: str, session_id: str) -> VectorAgentSessionDetail:
        item = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if item is None:
            raise not_found()
        sdata = getattr(item, "session_data", None) or {}
        runs = getattr(item, "runs", None) or []
        messages: list[VectorAgentSessionMessage] = []
        for run in runs:
            for msg in getattr(run, "messages", None) or []:
                role = getattr(msg, "role", None)
                content = getattr(msg, "content", None)
                if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                    messages.append(
                        VectorAgentSessionMessage(
                            role=role,
                            content=content,
                            created_at=getattr(msg, "created_at", None),
                        )
                    )
        return VectorAgentSessionDetail(
            session_id=item.session_id,
            title=sdata.get("session_name") if isinstance(sdata, dict) else None,
            created_at=getattr(item, "created_at", None),
            updated_at=getattr(item, "updated_at", None),
            run_count=len(runs),
            messages=messages,
        )

    async def delete_session(self, user_id: str, session_id: str) -> dict:
        existing = await self.db.get_session(
            session_id=session_id,
            session_type=SessionType.AGENT,
            user_id=user_id,
            deserialize=True,
        )
        if existing is None:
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
