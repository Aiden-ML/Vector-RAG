"""Agno-backed Vector Agent service sharing PostgreSQL (vector_rag) and Vector RAG/SQL tools."""

import json
import re
from collections.abc import AsyncIterator
from uuid import uuid4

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
)
from .tools import VectorTurnLedger, build_vector_tools

AGENT_DB_SCHEMA = "vector_agent"
AGENT_ID = "vector-assistant"
SQL_CITATION_PATTERN = re.compile(r"\[sql:\s*(Q\d+)\]", re.IGNORECASE)

VECTOR_AGENT_INSTRUCTIONS = [
    "You are Vector, an enterprise knowledge, codebase, and database assistant.",
    "Use vector_search_knowledge to retrieve grounded excerpts from internal documents, code, and synced tables.",
    "Use vector_list_db_connections, vector_get_db_schema, and vector_query_database when answering structured metrics or live database questions.",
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
    """Manage stateful Vector Agent turns, PostgreSQL sessions, and Agno user memories."""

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

    @property
    def llm_enabled(self) -> bool:
        settings = self._platform.settings
        return bool(settings.llm_base_url and settings.llm_api_key)

    def _build_model(self) -> OpenAILike:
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
        return OpenAILike(
            id=settings.llm_model,
            name="VectorLLM",
            provider="VectorOpenAILike",
            api_key=api_key,
            base_url=settings.llm_base_url.rstrip("/"),
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            async_client=async_client,
        )

    def _build_agent(
        self,
        user_id: str,
        session_id: str,
        tools: list,
        *,
        enable_memory: bool,
    ) -> Agent:
        return Agent(
            id=AGENT_ID,
            name="Vector Assistant",
            model=self._build_model(),
            db=self.db,
            user_id=user_id,
            session_id=session_id,
            tools=tools,
            instructions=VECTOR_AGENT_INSTRUCTIONS,
            add_history_to_context=True,
            num_history_runs=6,
            enable_agentic_memory=enable_memory,
            add_memories_to_context=enable_memory,
            tool_call_limit=6,
            markdown=True,
            telemetry=False,
        )

    def capabilities(self) -> VectorAgentCapabilitiesResponse:
        settings = self._platform.settings
        return VectorAgentCapabilitiesResponse(
            agno_version=agno.__version__,
            db_schema=AGENT_DB_SCHEMA,
            llm_enabled=self.llm_enabled,
            llm_model=settings.llm_model if self.llm_enabled else None,
            memory_enabled=True,
            modes=["auto", "rag_first", "sql_first"],
            tools=[
                "vector_search_knowledge",
                "vector_list_db_connections",
                "vector_get_db_schema",
                "vector_query_database",
                "agno_agentic_memory",
            ],
        )

    async def _prepare_turn(
        self, user_id: str, request: VectorAgentChatRequest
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
        )
        agent = self._build_agent(user_id, session_id, tools, enable_memory=request.enable_memory)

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

    async def chat(self, user_id: str, request: VectorAgentChatRequest) -> VectorAgentChatResponse:
        """Execute one synchronous Vector Agent turn with Agno session/memory persistence."""
        agent, ledger, session_id, prompt = await self._prepare_turn(user_id, request)
        try:
            output = await agent.arun(prompt, user_id=user_id, session_id=session_id, stream=False)
        except VectorError:
            raise
        except Exception:
            raise VectorError(
                "agent_execution_failed", "Vector Agent could not complete the request", 503
            ) from None

        answer_text = (
            output.content if isinstance(output.content, str) else str(output.content or "")
        )
        status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
            answer_text, ledger, strict_citations=request.strict_citations
        )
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
            usage=_extract_usage(getattr(output, "metrics", None)),
            warnings=warnings,
        )

    async def stream_chat(
        self, user_id: str, request: VectorAgentChatRequest
    ) -> AsyncIterator[str]:
        """Stream Vector Agent tool steps, answer deltas, and final verified citations over SSE."""
        if not self.llm_enabled:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

        agent, ledger, session_id, prompt = await self._prepare_turn(user_id, request)
        emitted_steps = 0
        for step in ledger.steps:
            yield _sse("step", step.model_dump(mode="json"))
            emitted_steps += 1

        chunks: list[str] = []
        run_id: str | None = None
        usage = VectorTokenUsage()
        try:
            async for event in agent.arun(
                prompt,
                user_id=user_id,
                session_id=session_id,
                stream=True,
                stream_events=True,
            ):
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
                        yield _sse("step", ledger.steps[emitted_steps].model_dump(mode="json"))
                        emitted_steps += 1
                elif ev_name == RunEvent.run_completed.value:
                    usage = _extract_usage(getattr(event, "metrics", None))
                    if not chunks and isinstance(getattr(event, "content", None), str):
                        chunks.append(event.content)
                        yield _sse("delta", {"text": event.content})
                elif ev_name == RunEvent.run_error.value:
                    yield _sse(
                        "error",
                        {"code": "agent_execution_failed", "message": "Vector Agent stream failed"},
                    )
                    return
        except VectorError as exc:
            yield _sse("error", {"code": exc.code, "message": str(exc)})
            return
        except Exception:
            yield _sse(
                "error",
                {"code": "agent_execution_failed", "message": "Vector Agent stream failed"},
            )
            return

        while emitted_steps < len(ledger.steps):
            yield _sse("step", ledger.steps[emitted_steps].model_dump(mode="json"))
            emitted_steps += 1

        if ledger.evidences or ledger.sql_receipts:
            yield _sse(
                "evidences",
                {
                    "evidences": [item.model_dump(mode="json") for item in ledger.evidences],
                    "sql_receipts": [item.model_dump(mode="json") for item in ledger.sql_receipts],
                },
            )

        full_answer = "".join(chunks)
        status, citations, invalid, sql_cites, warnings = _verify_turn_citations(
            full_answer, ledger, strict_citations=request.strict_citations
        )
        yield _sse(
            "final",
            VectorAgentChatResponse(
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
                usage=usage,
                warnings=warnings,
            ).model_dump(mode="json"),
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
