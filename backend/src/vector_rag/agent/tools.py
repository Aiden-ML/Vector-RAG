"""Server-bound Vector tools exposed to the Agno Agent loop."""

import asyncio
import json
from dataclasses import dataclass, field
from time import perf_counter
from uuid import UUID

from sqlalchemy import func, select

from ..core.errors import VectorError
from ..db_sync import owned_connection
from ..external_db import TableAccess, inspect_schema
from ..models import DBConnection, SQLAudit
from ..platform import Platform
from ..rag.contracts import VectorEvidence, VectorSearchFilters, VectorSearchRequest
from ..sql_gateway import blocked_sql, check_select, run_read_query
from .contracts import VectorAgentToolStep, VectorSQLReceipt

MAX_TOOL_EVIDENCE_CHARS = 1800
MAX_SQL_PREVIEW_ROWS = 50
MAX_SQL_PREVIEW_CHARS = 8000


@dataclass
class VectorTurnLedger:
    """Per-request evidence, SQL receipt, and step ledger isolated to one turn."""

    evidences: list[VectorEvidence] = field(default_factory=list)
    sql_receipts: list[VectorSQLReceipt] = field(default_factory=list)
    steps: list[VectorAgentToolStep] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    max_items: int | None = None

    def register_evidences(self, items: list[VectorEvidence]) -> list[VectorEvidence]:
        """Assign collision-free sequential ref_ids (E1, E2, ...) across multiple searches."""
        registered: list[VectorEvidence] = []
        existing_by_chunk = {ev.chunk_id: ev for ev in self.evidences}
        for item in items:
            if item.chunk_id in existing_by_chunk:
                registered.append(existing_by_chunk[item.chunk_id])
                continue
            ref_id = f"E{len(self.evidences) + 1}"
            tagged = item.model_copy(update={"ref_id": ref_id})
            self.evidences.append(tagged)
            existing_by_chunk[tagged.chunk_id] = tagged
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


def format_evidence_blocks(evidences: list[VectorEvidence]) -> str:
    """Format Vector evidences with exact [ref:E#] tags and bounded excerpts."""
    if not evidences:
        return (
            "No matching Vector knowledge-base chunks were found. "
            "Try rephrasing with exact identifiers or switching mode to 'sparse'."
        )
    lines: list[str] = []
    for item in evidences:
        loc = item.locator
        pos = f"{loc.file_path}:{loc.line_start}-{loc.line_end}"
        if loc.heading:
            pos += f" ({loc.heading})"
        if loc.page_number is not None:
            pos += f" [page {loc.page_number}]"
        text = item.parent_content or item.content
        if len(text) > MAX_TOOL_EVIDENCE_CHARS:
            text = text[:MAX_TOOL_EVIDENCE_CHARS] + "\n...[truncated]"
        lines.append(f"[ref:{item.ref_id}] {pos} v{item.version} score={item.score:.4f}\n{text}")
    return "\n\n---\n\n".join(lines)


def build_vector_tools(
    platform: Platform,
    user_id: str,
    ledger: VectorTurnLedger,
    *,
    default_top_k: int = 5,
    default_use_rerank: bool = False,
    default_rewrite: bool = False,
    default_filters: VectorSearchFilters | None = None,
) -> list:
    """Create owner-bound async tool callables for one Vector Agent turn.

    The authenticated user_id is captured strictly on the server side and never
    accepted from LLM tool arguments.
    """

    async def vector_search_knowledge(
        query: str,
        mode: str = "hybrid",
        top_k: int = default_top_k,
    ) -> str:
        """Search the user's Vector enterprise knowledge base (documents, code, synced DB rows).

        Args:
            query: Search query string containing key technical terms or identifiers.
            mode: Retrieval mode: 'hybrid' (default RRF), 'dense', or 'sparse' (exact keywords).
            top_k: Maximum number of evidence blocks to return (1-20).
        """
        started = perf_counter()
        safe_mode = mode if mode in {"hybrid", "dense", "sparse"} else "hybrid"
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
            res = await platform.rag.search(user_id, req)
            tagged = ledger.register_evidences(res.evidences)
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
            return format_evidence_blocks(tagged)
        except Exception as exc:
            duration = round(1000 * (perf_counter() - started))
            code = exc.code if isinstance(exc, VectorError) else "search_failed"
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
            items = (
                await session.scalars(
                    select(DBConnection)
                    .where(DBConnection.user_id == user_id, DBConnection.is_deleted.is_(False))
                    .order_by(DBConnection.created_at.desc(), DBConnection.id)
                    .limit(50)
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
        return payload

    return [
        vector_search_knowledge,
        vector_list_db_connections,
        vector_get_db_schema,
        vector_query_database,
    ]
