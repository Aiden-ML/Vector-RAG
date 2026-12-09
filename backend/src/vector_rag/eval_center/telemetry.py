"""Real-time full-link telemetry hub: PostgreSQL traces + Live SSE + OpenTelemetry/Arize Phoenix."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import timedelta
from uuid import UUID, uuid4

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from sqlalchemy import desc, func, select

from ..core.errors import not_found
from ..models import VectorTrace
from ..platform import Platform
from .contracts import (
    VectorSpanRecord,
    VectorTelemetrySummaryResponse,
    VectorTraceDetail,
    VectorTraceSummary,
)

log = logging.getLogger(__name__)
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")


def _extract_tokens(text: str) -> set[str]:
    return {tok.lower() for tok in TOKEN_RE.findall(text or "")}


def compute_grounding_scores(
    *,
    answer: str,
    contexts: list[str],
    valid_citations: int,
    invalid_citations: int,
    sql_citations: int = 0,
) -> dict[str, float]:
    """Compute real-time zero-latency TrustRAG grounding & citation quality scores."""
    total_valid = valid_citations + sql_citations
    total_cited = total_valid + invalid_citations
    if total_cited > 0:
        citation_accuracy = round(total_valid / total_cited, 4)
    elif contexts or sql_citations:
        citation_accuracy = 0.0
    else:
        citation_accuracy = 1.0 if answer.strip() else 0.0

    retrieval_hit = 1.0 if (contexts or sql_citations > 0) else 0.0

    ans_tokens = _extract_tokens(answer)
    ctx_tokens = _extract_tokens("\n".join(contexts))
    if ans_tokens and ctx_tokens:
        overlap = len(ans_tokens & ctx_tokens) / max(1, min(len(ans_tokens), 40))
        context_coverage = round(min(1.0, overlap), 4)
    elif sql_citations > 0 and ans_tokens:
        context_coverage = 0.85
    else:
        context_coverage = 0.0

    overall = round(
        0.45 * citation_accuracy + 0.35 * context_coverage + 0.20 * retrieval_hit,
        4,
    )
    return {
        "citation_accuracy": citation_accuracy,
        "context_coverage": context_coverage,
        "retrieval_hit": retrieval_hit,
        "overall_score": overall,
    }


def _percentile(values: list[int], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return float(ordered[idx])


def _row_to_summary(row: VectorTrace) -> VectorTraceSummary:
    return VectorTraceSummary(
        trace_id=row.id,
        otel_trace_id=row.otel_trace_id,
        kind=row.kind,
        status=row.status,
        session_id=row.session_id,
        mode=row.mode,
        query=row.query,
        latency_ms=row.latency_ms,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        total_tokens=row.total_tokens,
        citation_count=row.citation_count,
        invalid_citation_count=row.invalid_citation_count,
        tool_count=row.tool_count,
        scores=dict(row.scores or {}),
        warnings=list(row.warnings or []),
        created_at=row.created_at,
    )


class VectorTelemetryHub:
    """Persist full-link traces to PostgreSQL, push live SSE updates, and export OTLP to Phoenix."""

    def __init__(self, platform: Platform):
        self._platform = platform
        self._subscribers: dict[str, set[asyncio.Queue[dict]]] = {}
        self._otel_provider: TracerProvider | None = None
        self._otel_tracer = None
        endpoint = platform.settings.phoenix_collector_endpoint
        if platform.settings.telemetry_enabled and endpoint:
            try:
                resource = Resource.create(
                    {
                        "service.name": platform.settings.phoenix_project_name,
                        "openinference.project.name": platform.settings.phoenix_project_name,
                    }
                )
                provider = TracerProvider(resource=resource)
                exporter = OTLPSpanExporter(endpoint=endpoint, timeout=5)
                provider.add_span_processor(BatchSpanProcessor(exporter))
                self._otel_provider = provider
                self._otel_tracer = provider.get_tracer("vector_rag.observability")
            except Exception as exc:
                log.warning("OpenTelemetry Phoenix exporter disabled (%s)", type(exc).__name__)

    @property
    def phoenix_enabled(self) -> bool:
        return self._otel_tracer is not None

    def shutdown(self) -> None:
        if self._otel_provider is not None:
            with suppress(Exception):
                self._otel_provider.shutdown()

    def _emit_otel(
        self,
        *,
        kind: str,
        status: str,
        query: str,
        answer: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        spans: list[VectorSpanRecord],
        scores: dict[str, float],
    ) -> str:
        """Emit OpenInference-formatted parent and child spans to Arize Phoenix / OTLP."""
        if self._otel_tracer is None:
            return uuid4().hex
        try:
            with self._otel_tracer.start_as_current_span(f"vector.{kind}") as root:
                root.set_attribute(
                    "openinference.span.kind",
                    "AGENT" if kind.startswith("agent") else "CHAIN",
                )
                root.set_attribute("input.value", query[:1000])
                if answer:
                    root.set_attribute("output.value", answer[:2000])
                if prompt_tokens:
                    root.set_attribute("llm.token_count.prompt", prompt_tokens)
                if completion_tokens:
                    root.set_attribute("llm.token_count.completion", completion_tokens)
                if total_tokens:
                    root.set_attribute("llm.token_count.total", total_tokens)
                for key, val in scores.items():
                    root.set_attribute(f"vector.score.{key}", float(val))
                if status == "failed":
                    root.set_status(Status(StatusCode.ERROR))

                for child in spans:
                    with self._otel_tracer.start_as_current_span(child.span_name) as cspan:
                        cspan.set_attribute("openinference.span.kind", child.openinference_kind)
                        cspan.set_attribute("vector.component", child.component)
                        cspan.set_attribute("vector.duration_ms", child.duration_ms)
                        for ak, av in child.attributes.items():
                            if isinstance(av, (str, int, float, bool)):
                                cspan.set_attribute(f"vector.{ak}", av)
                        if child.status != "ok":
                            cspan.set_status(Status(StatusCode.ERROR))

                ctx = root.get_span_context()
                if ctx and ctx.trace_id:
                    return f"{ctx.trace_id:032x}"
        except Exception as exc:
            log.debug("OTLP span emission skipped (%s)", type(exc).__name__)
        return uuid4().hex

    def _broadcast(self, user_id: str, event: dict) -> None:
        queues = self._subscribers.get(user_id)
        if not queues:
            return
        for queue in list(queues):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    async def record_trace(
        self,
        *,
        user_id: str,
        kind: str,
        status: str,
        query: str,
        answer: str = "",
        session_id: str | None = None,
        mode: str | None = None,
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        citation_count: int = 0,
        invalid_citation_count: int = 0,
        tool_count: int = 0,
        spans: list[VectorSpanRecord] | None = None,
        scores: dict[str, float] | None = None,
        warnings: list[str] | None = None,
    ) -> VectorTraceSummary | None:
        """Persist one full-link trace to PostgreSQL, emit OTLP, and broadcast over live SSE."""
        if not self._platform.settings.telemetry_enabled:
            return None
        span_list = spans or []
        score_map = scores or {}
        otel_id = self._emit_otel(
            kind=kind,
            status=status,
            query=query,
            answer=answer,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            spans=span_list,
            scores=score_map,
        )
        try:
            async with self._platform.sessions.begin() as session:
                row = VectorTrace(
                    user_id=user_id,
                    otel_trace_id=otel_id,
                    kind=kind,
                    status=status,
                    session_id=session_id,
                    mode=mode,
                    query=query[:1000],
                    latency_ms=max(0, int(latency_ms)),
                    prompt_tokens=max(0, int(prompt_tokens or 0)),
                    completion_tokens=max(0, int(completion_tokens or 0)),
                    total_tokens=max(0, int(total_tokens or 0)),
                    citation_count=max(0, int(citation_count)),
                    invalid_citation_count=max(0, int(invalid_citation_count)),
                    tool_count=max(0, int(tool_count)),
                    spans=[s.model_dump(mode="json") for s in span_list],
                    scores=score_map,
                    warnings=list(warnings or [])[:20],
                )
                session.add(row)
                await session.flush()
                await session.refresh(row)
                summary = _row_to_summary(row)
            self._broadcast(user_id, summary.model_dump(mode="json"))
            return summary
        except Exception as exc:
            log.warning("Vector telemetry write skipped (%s)", type(exc).__name__)
            return None

    async def stream_live(self, user_id: str, *, include_recent: int = 5) -> AsyncIterator[str]:
        """Real-time SSE stream pushing live Vector traces as requests execute."""
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(user_id, set()).add(queue)
        try:
            if include_recent > 0:
                recent = await self.list_traces(user_id, limit=include_recent)
                yield (
                    f"event: snapshot\n"
                    f"data: {json.dumps({'traces': [t.model_dump(mode='json') for t in recent]}, ensure_ascii=False, default=str)}\n\n"
                )
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: trace\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                except TimeoutError:
                    yield "event: heartbeat\ndata: {}\n\n"
        finally:
            subs = self._subscribers.get(user_id)
            if subs:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(user_id, None)

    async def list_traces(
        self,
        user_id: str,
        *,
        kind: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[VectorTraceSummary]:
        stmt = select(VectorTrace).where(VectorTrace.user_id == user_id)
        if kind:
            stmt = stmt.where(VectorTrace.kind == kind)
        if status:
            stmt = stmt.where(VectorTrace.status == status)
        stmt = stmt.order_by(desc(VectorTrace.created_at), desc(VectorTrace.id)).limit(limit)
        async with self._platform.sessions() as session:
            rows = (await session.scalars(stmt)).all()
        return [_row_to_summary(row) for row in rows]

    async def get_trace(self, user_id: str, trace_id: UUID) -> VectorTraceDetail:
        async with self._platform.sessions() as session:
            row = await session.get(VectorTrace, (trace_id, user_id))
        if row is None:
            raise not_found()
        summary = _row_to_summary(row)
        return VectorTraceDetail(
            **summary.model_dump(),
            spans=[VectorSpanRecord.model_validate(s) for s in (row.spans or [])],
        )

    async def summary(
        self, user_id: str, *, window_hours: int = 24
    ) -> VectorTelemetrySummaryResponse:
        async with self._platform.sessions() as session:
            now = await session.scalar(select(func.clock_timestamp()))
            cutoff = now - timedelta(hours=window_hours)
            rows = (
                await session.scalars(
                    select(VectorTrace)
                    .where(VectorTrace.user_id == user_id, VectorTrace.created_at >= cutoff)
                    .order_by(desc(VectorTrace.created_at), desc(VectorTrace.id))
                    .limit(1000)
                )
            ).all()

        total = len(rows)
        if not total:
            return VectorTelemetrySummaryResponse(window_hours=window_hours)

        latencies = [r.latency_ms for r in rows]
        succeeded = sum(1 for r in rows if r.status in {"succeeded", "planned"})
        by_kind: dict[str, int] = {}
        by_status: dict[str, int] = {}
        cite_scores: list[float] = []
        overall_scores: list[float] = []
        for r in rows:
            by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
            by_status[r.status] = by_status.get(r.status, 0) + 1
            scores = r.scores or {}
            if isinstance(scores.get("citation_accuracy"), (int, float)):
                cite_scores.append(float(scores["citation_accuracy"]))
            if isinstance(scores.get("overall_score"), (int, float)):
                overall_scores.append(float(scores["overall_score"]))

        return VectorTelemetrySummaryResponse(
            window_hours=window_hours,
            total_traces=total,
            success_rate=round(succeeded / total, 4),
            avg_latency_ms=round(sum(latencies) / total, 2),
            p50_latency_ms=_percentile(latencies, 50),
            p95_latency_ms=_percentile(latencies, 95),
            total_tokens=sum(r.total_tokens for r in rows),
            avg_citation_accuracy=round(sum(cite_scores) / len(cite_scores), 4)
            if cite_scores
            else 0.0,
            avg_overall_score=round(sum(overall_scores) / len(overall_scores), 4)
            if overall_scores
            else 0.0,
            invalid_citation_traces=sum(1 for r in rows if r.invalid_citation_count > 0),
            tool_calls_total=sum(r.tool_count for r in rows),
            by_kind=by_kind,
            by_status=by_status,
            recent_traces=[_row_to_summary(r) for r in rows[:15]],
        )


def build_rag_spans(trace) -> list[VectorSpanRecord]:
    """Translate a VectorRetrievalTrace into OpenInference child spans."""
    spans: list[VectorSpanRecord] = []
    offset = 0
    for name, comp, oi_kind, ms, attrs in (
        (
            "rag.query_rewrite",
            "VectorQueryRewriter",
            "LLM",
            trace.rewrite_ms,
            {"effective_query": trace.effective_query[:200]},
        ),
        (
            "rag.embed_query",
            "EmbeddingClient",
            "EMBEDDING",
            trace.embed_ms,
            {"mode": trace.mode},
        ),
        (
            "rag.qdrant_retrieve",
            "VectorQdrantHybridRetriever",
            "RETRIEVER",
            trace.search_ms,
            {"mode": trace.mode, "candidate_count": trace.candidate_count},
        ),
        (
            "rag.pg_visibility_hydrate",
            "VectorVisibilityHydrator",
            "RETRIEVER",
            trace.visibility_ms,
            {"visible_count": trace.visible_count, "parent_hydrated": trace.parent_hydrated},
        ),
        (
            "rag.rerank",
            "VectorReranker",
            "RERANKER",
            trace.rerank_ms,
            {"applied": trace.rerank_applied, "returned_count": trace.returned_count},
        ),
    ):
        spans.append(
            VectorSpanRecord(
                span_name=name,
                component=comp,
                openinference_kind=oi_kind,
                status="ok",
                start_ms=offset,
                duration_ms=max(0, int(ms)),
                attributes=attrs,
            )
        )
        offset += max(0, int(ms))
    return spans
