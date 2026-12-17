"""提供由服务端绑定账户的检索、SQL、工作区、网页和子智能体工具。"""

import asyncio
import json
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

from agno.agent import Agent
from sqlalchemy import func, select

from ..core.errors import VectorError
from ..db_sync import owned_connection
from ..external_db import TableAccess, inspect_schema
from ..models import DBConnection, SQLAudit
from ..platform import Platform
from ..rag.contracts import (
    DEFAULT_TOP_K,
    DEFAULT_USE_RERANK,
    VectorEvidence,
    VectorSearchFilters,
    VectorSearchRequest,
    VectorTokenUsage,
    add_usage,
)
from ..rag.evidence_context import evidence_block, prepare_evidence
from ..rag.facts import propose_claims, select_facts
from ..sql_gateway import blocked_sql, check_select, run_read_query
from .contracts import VectorAgentToolStep, VectorSQLReceipt
from .knowledge_model import knowledge_client
from .web import fetch_webpage
from .workspace import (
    build_workspace_tree,
    read_workspace_file,
    write_workspace_artifact,
)

MAX_SQL_PREVIEW_ROWS = 50
MAX_SQL_PREVIEW_CHARS = 8000

SUBAGENT_ROLES = ("knowledge_researcher", "data_analyst", "report_writer")
SpecialistName = Literal["knowledge_researcher", "data_analyst", "report_writer"]


@dataclass
class VectorTurnLedger:
    """保存本轮检索证据、SQL 凭证、产物和执行步骤。"""

    evidences: list[VectorEvidence] = field(default_factory=list)
    sql_receipts: list[VectorSQLReceipt] = field(default_factory=list)
    # 仅供本轮重写复用，禁止把行数据写入持久化凭证或事件。
    sql_previews: dict[str, str] = field(default_factory=dict, repr=False)
    steps: list[VectorAgentToolStep] = field(default_factory=list)
    artifacts_written: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    max_items: int | None = None
    fact_checked: bool = False
    fact_usage: VectorTokenUsage = field(default_factory=VectorTokenUsage)

    def register_evidences(self, items: list[VectorEvidence]) -> list[VectorEvidence]:
        """为同一回合多次检索产生的证据顺序分配唯一编号，如 E1、E2。"""
        registered: list[VectorEvidence] = []
        existing_by_chunk = {(ev.chunk_id, ev.content): ev for ev in self.evidences}
        last_ref = max((int(ev.ref_id[1:]) for ev in self.evidences), default=0)
        for item in items:
            key = (item.chunk_id, item.content)
            if key in existing_by_chunk:
                registered.append(existing_by_chunk[key])
                continue
            last_ref += 1
            ref_id = f"E{last_ref}"
            tagged = item.model_copy(update={"ref_id": ref_id})
            self.evidences.append(tagged)
            existing_by_chunk[key] = tagged
            registered.append(tagged)
        if self.max_items is not None and len(self.evidences) > self.max_items:
            del self.evidences[: len(self.evidences) - self.max_items]
        return registered

    def register_sql(
        self, connection_id: UUID, columns: list[str], row_count: int, duration_ms: int
    ) -> VectorSQLReceipt:
        receipt = VectorSQLReceipt(
            ref_id=f"Q{len(self.sql_receipts) + 1}",
            connection_id=connection_id,
            columns=columns,
            row_count=row_count,
            duration_ms=duration_ms,
        )
        self.sql_receipts.append(receipt)
        if self.max_items is not None and len(self.sql_receipts) > self.max_items:
            del self.sql_receipts[: len(self.sql_receipts) - self.max_items]
        return receipt

    def record_step(self, step: VectorAgentToolStep) -> None:
        self.steps.append(step)
        if self.max_items is not None and len(self.steps) > self.max_items:
            del self.steps[: len(self.steps) - self.max_items]

    def record_artifact(self, path: str) -> None:
        if path not in self.artifacts_written:
            self.artifacts_written.append(path)


def format_evidence_blocks(evidences: list[VectorEvidence]) -> str:
    """把已分配预算和编号的窗口按 [ref:E#] 格式输出，不再截断。"""
    if not evidences:
        return (
            "No matching Vector knowledge-base chunks were found. "
            "Try rephrasing with exact identifiers or switching mode to 'sparse'."
        )
    return "\n\n---\n\n".join(evidence_block(item) for item in evidences)


def build_vector_tools(
    platform: Platform,
    user_id: str,
    ledger: VectorTurnLedger,
    *,
    default_top_k: int = DEFAULT_TOP_K,
    default_use_rerank: bool = DEFAULT_USE_RERANK,
    default_rewrite: bool = False,
    default_filters: VectorSearchFilters | None = None,
    read_only: bool = False,
    enable_subagents: bool = False,
    include_groups: set[str] | None = None,
    turn_budget: Any = None,
    allowed_db_connection_ids: set[UUID] | None = None,
) -> list:
    """创建限于当前账户的异步工具。账户身份由服务端绑定，模型传参无法更改。"""
    groups = include_groups or {"rag", "sql", "workspace", "web"}

    async def vector_search_knowledge(
        query: str,
        mode: str = "hybrid",
        top_k: int = default_top_k,
    ) -> str:
        """Search the user's Vector enterprise knowledge base (documents, code, synced DB rows).

        Args:
            query: Search query string containing key technical terms or identifiers.
            mode: Retrieval mode: 'hybrid' (default RRF), 'dense', or 'sparse' (exact keywords), or 'hybrid_graph' (includes verified relationships).
            top_k: Maximum number of evidence blocks to return (1-20).
        """
        started = perf_counter()
        safe_mode = mode if mode in {"hybrid", "dense", "sparse", "hybrid_graph"} else "hybrid"
        safe_k = max(1, min(int(top_k), 20))
        try:
            req = VectorSearchRequest(
                query=query,
                mode=safe_mode,
                top_k=safe_k,
                use_rerank=default_use_rerank,
                rewrite_query=default_rewrite,
                include_parent=True,
                filters=default_filters,
            )
            model = getattr(platform.rag, "fact_model", None)
            if model is not None:
                ledger.fact_checked = True
            res = await platform.rag.search(user_id, req)
            if model is not None:
                async with knowledge_client(platform) as llm:
                    claims, usage = await propose_claims(llm, query, res.evidences)
                ledger.fact_usage = add_usage(ledger.fact_usage, usage)
                items = await select_facts(model, claims, res.evidences)
            else:
                items = prepare_evidence(query, res.evidences)
            tagged = ledger.register_evidences(items)
            ledger.warnings.extend(res.warnings)
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_search_knowledge",
                    arguments={"query": query, "mode": safe_mode, "top_k": safe_k},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"returned {len(tagged)} evidence block(s)",
                )
            )
            if model is not None and not tagged:
                return "INSUFFICIENT. No verified evidence. Do not invent facts or citations."
            return format_evidence_blocks(tagged)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "search_failed"
            if ledger.fact_checked:
                ledger.warnings.extend([code, "grounding_unavailable"])
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_search_knowledge",
                    arguments={"query": query, "mode": safe_mode, "top_k": safe_k},
                    status="failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Knowledge search failed ({code})."

    async def vector_list_db_connections() -> str:
        """List external databases configured by the current user and their allowlisted tables."""
        started = perf_counter()
        async with platform.sessions() as session:
            stmt = select(DBConnection).where(
                DBConnection.user_id == user_id, DBConnection.is_deleted.is_(False)
            )
            if allowed_db_connection_ids:
                stmt = stmt.where(DBConnection.id.in_(allowed_db_connection_ids))
            items = (
                await session.scalars(
                    stmt.order_by(DBConnection.created_at.desc(), DBConnection.id).limit(50)
                )
            ).all()
        duration = round(1000 * (perf_counter() - started))
        summary_rows = [
            {
                "connection_id": str(item.id),
                "name": item.name,
                "dialect": item.dialect,
                "health": item.health,
                "tables": [f"{t['schema_name']}.{t['table_name']}" for t in item.tables],
            }
            for item in items
        ]
        ledger.record_step(
            VectorAgentToolStep(
                tool_name="vector_list_db_connections",
                arguments={},
                status="succeeded",
                duration_ms=duration,
                summary=f"found {len(summary_rows)} connection(s)",
            )
        )
        if not summary_rows:
            return "No external database connections are configured for this user."
        return json.dumps(summary_rows, ensure_ascii=False)

    async def vector_get_db_schema(connection_id: str) -> str:
        """Inspect allowlisted table schemas (columns, types, comments, keys) for a connection.

        Args:
            connection_id: UUID string of a connection returned by vector_list_db_connections.
        """
        started = perf_counter()
        try:
            conn_uuid = UUID(connection_id)
        except ValueError:
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_get_db_schema",
                    arguments={"connection_id": connection_id},
                    status="failed",
                    duration_ms=0,
                    summary="invalid_connection_id",
                )
            )
            return "Invalid connection_id UUID."

        if allowed_db_connection_ids and conn_uuid not in allowed_db_connection_ids:
            return "Connection is outside the @db scope selected for this turn."
        try:
            async with platform.sessions() as session:
                snapshot = await owned_connection(session, user_id, conn_uuid)
            tables = snapshot.schema_cache
            if tables is None:
                tables = await asyncio.to_thread(
                    inspect_schema,
                    platform.settings,
                    platform.cipher.decrypt(snapshot.encrypted_dsn),
                    [TableAccess.model_validate(t) for t in snapshot.tables],
                )
                async with platform.sessions.begin() as session:
                    item = await owned_connection(session, user_id, conn_uuid, write=True)
                    if item.revision == snapshot.revision:
                        item.schema_cache = tables
                        item.health = "online"
                        item.checked_at = await session.scalar(select(func.clock_timestamp()))
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_get_db_schema",
                    arguments={"connection_id": connection_id},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"loaded {len(tables or [])} table schema(s)",
                )
            )
            return json.dumps(
                {"connection_id": connection_id, "dialect": snapshot.dialect, "tables": tables},
                ensure_ascii=False,
            )
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "schema_unavailable"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_get_db_schema",
                    arguments={"connection_id": connection_id},
                    status="failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Could not load database schema ({code})."

    async def vector_query_database(connection_id: str, sql: str) -> str:
        """Execute a safe read-only SELECT query over allowlisted tables via Vector's SQL gateway.

        Args:
            connection_id: UUID string of a connection from vector_list_db_connections.
            sql: A single read-only SELECT statement referencing only allowlisted tables.
        """
        started = perf_counter()
        try:
            conn_uuid = UUID(connection_id)
        except ValueError:
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_query_database",
                    arguments={"connection_id": connection_id},
                    status="blocked",
                    duration_ms=0,
                    summary="invalid_connection_id",
                )
            )
            return "Invalid connection_id UUID."

        if allowed_db_connection_ids and conn_uuid not in allowed_db_connection_ids:
            return "Connection is outside the @db scope selected for this turn."
        try:
            async with platform.sessions() as session:
                snapshot = await owned_connection(session, user_id, conn_uuid)
        except VectorError as exc:
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_query_database",
                    arguments={"connection_id": connection_id},
                    status="failed",
                    duration_ms=duration,
                    summary=exc.code,
                )
            )
            return f"Connection unavailable ({exc.code})."

        audit_text = blocked_sql(sql)
        row_count = 0
        issue: VectorError | None = None
        result: dict | None = None
        try:
            allowlist = [TableAccess.model_validate(t) for t in snapshot.tables]
            checked = check_select(sql, snapshot.dialect, allowlist)
            audit_text = checked.audit_sql
            dsn = platform.cipher.decrypt(snapshot.encrypted_dsn)
            result = await asyncio.to_thread(run_read_query, platform.settings, dsn, checked)
            row_count = len(result["rows"])
            status = "succeeded"
        except VectorError as exc:
            status = "blocked" if exc.code == "sql_blocked" else "failed"
            issue = exc
        except Exception:
            status = "failed"
            issue = VectorError(
                "query_failed", "External database could not complete the query", 502
            )

        async with platform.sessions.begin() as session:
            try:
                item = await owned_connection(session, user_id, conn_uuid, share=True)
                if item.revision != snapshot.revision:
                    raise VectorError(
                        "connection_changed", "The connection changed during the query", 409
                    )
            except VectorError as exc:
                status = "failed"
                row_count = 0
                issue = exc
            duration = int((perf_counter() - started) * 1000)
            session.add(
                SQLAudit(
                    user_id=user_id,
                    connection_id=conn_uuid,
                    sql=audit_text,
                    status=status,
                    duration_ms=duration,
                    row_count=row_count,
                )
            )

        if issue is not None or result is None:
            code = issue.code if issue else "query_failed"
            msg = str(issue) if issue else "Query failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_query_database",
                    arguments={"connection_id": connection_id, "sql": audit_text},
                    status="blocked" if status == "blocked" else "failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return (
                f"SQL query {status} ({code}): {msg}. "
                "Inspect the schema with vector_get_db_schema and fix the SELECT statement."
            )

        receipt = ledger.register_sql(conn_uuid, result["columns"], row_count, duration)
        ledger.record_step(
            VectorAgentToolStep(
                tool_name="vector_query_database",
                arguments={"connection_id": connection_id, "sql": audit_text},
                status="succeeded",
                duration_ms=duration,
                summary=f"[{receipt.ref_id}] {row_count} row(s)",
            )
        )
        preview = result["rows"][:MAX_SQL_PREVIEW_ROWS]
        payload = json.dumps(
            {
                "citation_tag": f"[sql:{receipt.ref_id}]",
                "columns": result["columns"],
                "row_count": row_count,
                "truncated": row_count > MAX_SQL_PREVIEW_ROWS,
                "rows": preview,
            },
            ensure_ascii=False,
        )
        if len(payload) > MAX_SQL_PREVIEW_CHARS:
            payload = payload[:MAX_SQL_PREVIEW_CHARS] + "...[truncated]"
        ledger.sql_previews[receipt.ref_id] = payload
        return payload

    async def vector_list_workspace_files(scope: str = "all", prefix: str = "") -> str:
        """Browse the folder tree of the user's knowledge files and sandbox artifacts.

        Args:
            scope: 'all', 'knowledge' (ingested repo/docs), or 'artifacts' (generated files).
            prefix: Optional relative folder prefix to filter results.
        """
        started = perf_counter()
        safe_scope = scope if scope in {"all", "knowledge", "artifacts"} else "all"
        try:
            tree = await build_workspace_tree(
                platform,
                user_id,
                scope=safe_scope,
                prefix=prefix,  # type: ignore[arg-type]
            )
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_list_workspace_files",
                    arguments={"scope": safe_scope, "prefix": prefix},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"{tree['total_files']} file(s)",
                )
            )
            return json.dumps(tree, ensure_ascii=False)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "workspace_list_failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_list_workspace_files",
                    arguments={"scope": safe_scope, "prefix": prefix},
                    status="failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Workspace listing failed ({code})."

    async def vector_read_workspace_file(
        scope: str,
        path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> str:
        """Read a bounded line range from an ingested knowledge file or sandbox artifact.

        Args:
            scope: Either 'knowledge' or 'artifacts'.
            path: Relative POSIX file path returned by vector_list_workspace_files.
            start_line: 1-based start line number.
            end_line: 1-based inclusive end line number.
        """
        started = perf_counter()
        safe_scope = "artifacts" if scope == "artifacts" else "knowledge"
        try:
            preview = await read_workspace_file(
                platform,
                user_id,
                scope=safe_scope,  # type: ignore[arg-type]
                path=path,
                start_line=start_line,
                end_line=end_line,
            )
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_read_workspace_file",
                    arguments={"scope": safe_scope, "path": path},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"lines {preview['start_line']}-{preview['end_line']}/{preview['total_lines']}",
                )
            )
            return json.dumps(preview, ensure_ascii=False)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "workspace_read_failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_read_workspace_file",
                    arguments={"scope": safe_scope, "path": path},
                    status="failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Could not read file ({code})."

    async def vector_write_workspace_file(path: str, content: str) -> str:
        """Write a Markdown report, SQL script, or text artifact into the user's sandbox.

        Args:
            path: Relative path inside artifacts/ (e.g., 'reports/revenue-q4.md').
            content: Full UTF-8 text content to save.
        """
        started = perf_counter()
        try:
            receipt = write_workspace_artifact(platform, user_id, path=path, content=content)
            ledger.record_artifact(receipt["path"])
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_write_workspace_file",
                    arguments={"path": receipt["path"]},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"wrote {receipt['size_bytes']} byte(s)",
                )
            )
            return json.dumps(receipt, ensure_ascii=False)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "workspace_write_failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_write_workspace_file",
                    arguments={"path": path},
                    status="blocked" if code == "invalid_path" else "failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Could not write workspace file ({code})."

    async def vector_fetch_webpage(url: str, max_chars: int = 6000) -> str:
        """Fetch and extract readable text/links from an external http(s) URL (SSRF-guarded).

        Args:
            url: External http:// or https:// URL to read.
            max_chars: Maximum characters of extracted readable content (500-16000).
        """
        started = perf_counter()
        try:
            page = await fetch_webpage(platform, url, max_chars=max_chars)
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_fetch_webpage",
                    arguments={"url": url},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"HTTP {page['status_code']} ({len(page['content'])} chars)",
                )
            )
            return json.dumps(page, ensure_ascii=False)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "web_fetch_failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_fetch_webpage",
                    arguments={"url": url},
                    status="blocked" if code in {"web_host_denied", "invalid_url"} else "failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Webpage fetch failed ({code}): {exc}"

    async def vector_delegate_subagent(specialist: str, task: str) -> str:
        """Delegate a focused sub-task to a specialized Vector Subagent sharing this turn's ledger.

        Args:
            specialist: One of 'knowledge_researcher', 'data_analyst', or 'report_writer'.
            task: Concrete instructions and expected output for the subagent.
        """
        started = perf_counter()
        role = specialist.strip().lower()
        if role not in SUBAGENT_ROLES:
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_delegate_subagent",
                    arguments={"specialist": specialist},
                    status="failed",
                    duration_ms=0,
                    summary="unknown_specialist",
                )
            )
            return f"Unknown specialist '{specialist}'. Use one of: {', '.join(SUBAGENT_ROLES)}."

        role_specs = {
            "knowledge_researcher": (
                {"rag", "web", "workspace"},
                True,
                [
                    "You are Vector Knowledge Researcher, a specialist subagent.",
                    "Search internal knowledge and workspace files thoroughly and return concise grounded findings.",
                    "Always preserve exact [ref:E#] citation tags returned by vector_search_knowledge.",
                ],
            ),
            "data_analyst": (
                {"sql"},
                True,
                [
                    "You are Vector Data Analyst, a specialist subagent for live SQL analytics.",
                    "Inspect connections and schemas before querying, run safe read-only SELECTs, and retry once on SQL errors.",
                    "Always preserve exact [sql:Q#] citation tags returned by vector_query_database.",
                ],
            ),
            "report_writer": (
                {"workspace"},
                False,
                [
                    "You are Vector Report Writer, a specialist subagent.",
                    "Draft structured Markdown reports and save them via vector_write_workspace_file.",
                    "Preserve all [ref:E#] and [sql:Q#] citations supplied in your task brief.",
                ],
            ),
        }
        sub_groups, sub_ro, sub_instructions = role_specs[role]
        sub_tools = build_vector_tools(
            platform,
            user_id,
            ledger,
            default_top_k=default_top_k,
            default_use_rerank=default_use_rerank,
            default_rewrite=default_rewrite,
            default_filters=default_filters,
            read_only=read_only or sub_ro,
            enable_subagents=False,
            include_groups=sub_groups,
            turn_budget=turn_budget,
            allowed_db_connection_ids=allowed_db_connection_ids,
        )
        try:
            subagent = Agent(
                id=f"vector-subagent-{role}",
                name=f"Vector {role.replace('_', ' ').title()}",
                model=platform.agent._build_model(turn_budget=turn_budget),
                tools=sub_tools,
                instructions=sub_instructions,
                tool_call_limit=5,
                telemetry=False,
            )
            output = await subagent.arun(task, stream=False)
            if turn_budget is not None:
                turn_budget.raise_if_exceeded()
            text = output.content if isinstance(output.content, str) else str(output.content or "")
            duration = round(1000 * (perf_counter() - started))
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_delegate_subagent",
                    arguments={"specialist": role, "task": task[:160]},
                    status="succeeded",
                    duration_ms=duration,
                    summary=f"{role} completed ({len(text)} chars)",
                )
            )
            return text or f"{role} produced an empty response."
        except Exception as exc:
            if turn_budget is not None:
                turn_budget.raise_if_exceeded()
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "subagent_failed"
            ledger.record_step(
                VectorAgentToolStep(
                    tool_name="vector_delegate_subagent",
                    arguments={"specialist": role, "task": task[:160]},
                    status="failed",
                    duration_ms=duration,
                    summary=code,
                )
            )
            return f"Subagent '{role}' failed ({code})."

    tools: list = []
    if "rag" in groups:
        tools.append(vector_search_knowledge)
    if "sql" in groups:
        tools.extend([vector_list_db_connections, vector_get_db_schema, vector_query_database])
    if "workspace" in groups:
        tools.extend([vector_list_workspace_files, vector_read_workspace_file])
        if not read_only:
            tools.append(vector_write_workspace_file)
    if "web" in groups and platform.settings.web_fetch_enabled:
        tools.append(vector_fetch_webpage)
    if enable_subagents:
        tools.append(vector_delegate_subagent)
    return tools
