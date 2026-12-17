"""保存运行轨迹，通过 SSE 推送，并支持 OTLP 导出。"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import contextmanager, suppress
from datetime import timedelta
from time import monotonic, time_ns
from uuid import UUID, uuid4

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from sqlalchemy import asc, desc, func, or_, select, text

from ..core.errors import not_found
from ..models import VectorTrace
from ..platform import Platform
from .contracts import (
    VectorSpanRecord,
    VectorTelemetrySummaryResponse,
    VectorTraceDetail,
    VectorTraceSummary,
)
from .langfuse import open_langfuse_provider, record_langfuse_span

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
    """计算引用准确率和答案依据的覆盖指标。"""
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
    """将轨迹保存到 PostgreSQL、向订阅者推送，并导出 OTLP。"""

    def __init__(self, platform: Platform):
        self._platform = platform
        self._subscribers: dict[str, set[asyncio.Queue[dict]]] = {}
        self._otel_provider: TracerProvider | None = None
        self._otel_tracer = None
        self._langfuse_provider: TracerProvider | None = None
        try:
            self._langfuse_provider = open_langfuse_provider(platform.settings)
        except Exception as exc:
            log.warning("Langfuse exporter disabled (%s)", type(exc).__name__)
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
        if self._langfuse_provider is not None:
            with suppress(Exception):
                self._langfuse_provider.shutdown()

    @contextmanager
    def _recorded_span(self, name: str, start_ns: int, end_ns: int):
        """复用已完成请求的起止时间，避免将导出开销误记为调用延迟。"""
        with self._otel_tracer.start_as_current_span(
            name, start_time=start_ns, end_on_exit=False
        ) as span:
            try:
                yield span
            finally:
                span.end(end_time=end_ns)

    def _emit_otel(
        self,
        *,
        kind: str,
        status: str,
        query: str,
        answer: str,
        latency_ms: int,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        spans: list[VectorSpanRecord],
        scores: dict[str, float],
    ) -> str:
        """按 OpenInference 语义生成父子步骤并交给已配置的 OTLP 导出器。"""
        if self._otel_tracer is None:
            return uuid4().hex
        try:
            end_ns = time_ns()
            start_ns = end_ns - max(0, latency_ms) * 1_000_000
            with self._recorded_span(f"vector.{kind}", start_ns, end_ns) as root:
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
                    child_start = min(end_ns, start_ns + max(0, child.start_ms) * 1_000_000)
                    child_end = min(end_ns, child_start + max(0, child.duration_ms) * 1_000_000)
                    with self._recorded_span(child.span_name, child_start, child_end) as cspan:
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
        """保存一条完整轨迹，导出后向 SSE 订阅者推送。"""
        if not self._platform.settings.telemetry_enabled:
            return None
        span_list = spans or []
        score_map = scores or {}
        otel_id = self._emit_otel(
            kind=kind,
            status=status,
            query=query,
            answer=answer,
            latency_ms=latency_ms,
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
            if self._langfuse_provider is not None:
                record_langfuse_span(self._langfuse_provider, summary, span_list)
            return summary
        except Exception as exc:
            log.warning("Vector telemetry write skipped (%s)", type(exc).__name__)
            return None

    async def stream_live(
        self,
        user_id: str,
        *,
        include_recent: int = 5,
        poll_interval_seconds: float = 0.4,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[str]:
        """通过 SSE 推送由 API 或 Worker 完成的轨迹。"""
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=200)
        self._subscribers.setdefault(user_id, set()).add(queue)
        seen_ids: dict[str, None] = {}
        max_seen = 50_000
        lookback = timedelta(seconds=15)
        page_size = 100

        def _mark_seen(rid: str) -> None:
            seen_ids[rid] = None
            if len(seen_ids) > max_seen:
                oldest = next(iter(seen_ids))
                seen_ids.pop(oldest, None)

        watermark_ts = None
        try:
            async with self._platform.sessions.begin() as session:
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                now_ts = await session.scalar(select(func.clock_timestamp()))
                latest_rows = (
                    await session.scalars(
                        select(VectorTrace)
                        .where(VectorTrace.user_id == user_id)
                        .order_by(desc(VectorTrace.created_at), desc(VectorTrace.id))
                        .limit(max(include_recent, 1))
                    )
                ).all()
                watermark_ts = latest_rows[0].created_at if latest_rows else now_ts
                pre_ids = (
                    await session.scalars(
                        select(VectorTrace.id).where(
                            VectorTrace.user_id == user_id,
                            VectorTrace.created_at >= watermark_ts - lookback,
                        )
                    )
                ).all()
            for pid in pre_ids:
                _mark_seen(str(pid))
            for row in latest_rows:
                _mark_seen(str(row.id))
            if include_recent > 0:
                recent = [_row_to_summary(row) for row in latest_rows[:include_recent]]
                yield (
                    f"event: snapshot\n"
                    f"data: {json.dumps({'traces': [t.model_dump(mode='json') for t in recent]}, ensure_ascii=False, default=str)}\n\n"
                )

            last_emit = monotonic()
            while True:
                emitted = False
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=poll_interval_seconds)
                    tid = str(event.get("trace_id", ""))
                    if tid and tid not in seen_ids:
                        _mark_seen(tid)
                        yield (
                            f"event: trace\n"
                            f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                        )
                        emitted = True
                        last_emit = monotonic()
                except TimeoutError:
                    pass

                # 在回看窗口内按创建时间和 ID 翻页，避免同一时间的记录超过一页时漏读。
                # 同时接收提交较晚的旧时间记录，过滤已推送项和订阅前历史。
                scan_ts = watermark_ts - lookback
                scan_id: UUID | None = None
                while True:
                    async with self._platform.sessions() as session:
                        stmt = select(VectorTrace).where(VectorTrace.user_id == user_id)
                        if scan_id is None:
                            stmt = stmt.where(VectorTrace.created_at >= scan_ts)
                        else:
                            stmt = stmt.where(
                                or_(
                                    VectorTrace.created_at > scan_ts,
                                    (VectorTrace.created_at == scan_ts)
                                    & (VectorTrace.id > scan_id),
                                )
                            )
                        page_rows = (
                            await session.scalars(
                                stmt.order_by(
                                    asc(VectorTrace.created_at), asc(VectorTrace.id)
                                ).limit(page_size)
                            )
                        ).all()
                    if not page_rows:
                        break
                    for row in page_rows:
                        scan_ts = row.created_at
                        scan_id = row.id
                        if watermark_ts is None or row.created_at > watermark_ts:
                            watermark_ts = row.created_at
                        rid = str(row.id)
                        if rid in seen_ids:
                            continue
                        _mark_seen(rid)
                        payload = _row_to_summary(row).model_dump(mode="json")
                        yield (
                            f"event: trace\n"
                            f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
                        )
                        emitted = True
                        last_emit = monotonic()
                    if len(page_rows) < page_size:
                        break

                if not emitted and (monotonic() - last_emit) >= heartbeat_seconds:
                    yield "event: heartbeat\ndata: {}\n\n"
                    last_emit = monotonic()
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
        """在 PostgreSQL 中汇总给定时间范围内的运行指标和质量指标。"""
        async with self._platform.sessions.begin() as session:
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            now = await session.scalar(select(func.clock_timestamp()))
            cutoff = now - timedelta(hours=window_hours)
            agg_row = (
                (
                    await session.execute(
                        text(
                            """
                        SELECT
                            COUNT(*)::bigint AS total_traces,
                            COUNT(*) FILTER (WHERE status IN ('succeeded', 'planned'))::bigint AS succeeded_traces,
                            COALESCE(AVG(latency_ms), 0)::double precision AS avg_latency_ms,
                            COALESCE(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::double precision AS p50_latency_ms,
                            COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)::double precision AS p95_latency_ms,
                            COALESCE(SUM(total_tokens), 0)::bigint AS total_tokens,
                            COUNT(*) FILTER (WHERE invalid_citation_count > 0)::bigint AS invalid_citation_traces,
                            COALESCE(SUM(tool_count), 0)::bigint AS tool_calls_total,
                            COALESCE(
                                AVG(
                                    CASE
                                        WHEN jsonb_typeof(scores -> 'citation_accuracy') = 'number'
                                        THEN (scores ->> 'citation_accuracy')::double precision
                                    END
                                ),
                                0
                            )::double precision AS avg_citation_accuracy,
                            COALESCE(
                                AVG(
                                    CASE
                                        WHEN jsonb_typeof(scores -> 'overall_score') = 'number'
                                        THEN (scores ->> 'overall_score')::double precision
                                    END
                                ),
                                0
                            )::double precision AS avg_overall_score
                        FROM vector_traces
                        WHERE user_id = :user_id AND created_at >= :cutoff
                        """
                        ),
                        {"user_id": user_id, "cutoff": cutoff},
                    )
                )
                .mappings()
                .one()
            )

            total = int(agg_row["total_traces"] or 0)
            if not total:
                return VectorTelemetrySummaryResponse(window_hours=window_hours)

            by_kind_rows = (
                await session.execute(
                    select(VectorTrace.kind, func.count())
                    .where(VectorTrace.user_id == user_id, VectorTrace.created_at >= cutoff)
                    .group_by(VectorTrace.kind)
                )
            ).all()
            by_status_rows = (
                await session.execute(
                    select(VectorTrace.status, func.count())
                    .where(VectorTrace.user_id == user_id, VectorTrace.created_at >= cutoff)
                    .group_by(VectorTrace.status)
                )
            ).all()
            recent_rows = (
                await session.scalars(
                    select(VectorTrace)
                    .where(VectorTrace.user_id == user_id, VectorTrace.created_at >= cutoff)
                    .order_by(desc(VectorTrace.created_at), desc(VectorTrace.id))
                    .limit(15)
                )
            ).all()

        return VectorTelemetrySummaryResponse(
            window_hours=window_hours,
            total_traces=total,
            success_rate=round(int(agg_row["succeeded_traces"] or 0) / total, 4),
            avg_latency_ms=round(float(agg_row["avg_latency_ms"] or 0.0), 2),
            p50_latency_ms=round(float(agg_row["p50_latency_ms"] or 0.0), 2),
            p95_latency_ms=round(float(agg_row["p95_latency_ms"] or 0.0), 2),
            total_tokens=int(agg_row["total_tokens"] or 0),
            avg_citation_accuracy=round(float(agg_row["avg_citation_accuracy"] or 0.0), 4),
            avg_overall_score=round(float(agg_row["avg_overall_score"] or 0.0), 4),
            invalid_citation_traces=int(agg_row["invalid_citation_traces"] or 0),
            tool_calls_total=int(agg_row["tool_calls_total"] or 0),
            by_kind={str(k): int(v) for k, v in by_kind_rows},
            by_status={str(k): int(v) for k, v in by_status_rows},
            recent_traces=[_row_to_summary(r) for r in recent_rows],
        )


def build_rag_spans(trace) -> list[VectorSpanRecord]:
    """将检索步骤转换成符合 OpenInference 约定的子步骤。"""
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
            "rag.graph_retrieve",
            "VectorGraphRetriever",
            "RETRIEVER",
            trace.graph_ms,
            {
                "candidate_count": trace.graph_candidate_count,
                "seed_count": trace.graph_seed_count,
                "edge_count": trace.graph_edge_count,
                "new_candidate_count": trace.graph_new_candidate_count,
            },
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
        if name == "rag.graph_retrieve" and trace.mode not in {"graph", "hybrid_graph"}:
            continue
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
