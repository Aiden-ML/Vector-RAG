"""通过网关配置的外部连接导出运行指标，不传送会话正文。"""

import logging
from hmac import digest
from time import time_ns

from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode, set_span_in_context

from ..core.config import Settings
from .contracts import VectorSpanRecord, VectorTraceSummary

log = logging.getLogger(__name__)


def open_langfuse_provider(settings: Settings) -> TracerProvider | None:
    """配置了内部中继时，启动独立的批量导出器。"""
    endpoint = settings.langfuse_relay_endpoint
    if not settings.telemetry_enabled or not endpoint or not settings.jwt_secret:
        return None
    token = digest(
        settings.jwt_secret.get_secret_value().encode(), b"vector-langfuse-otlp-v1", "sha256"
    ).hex()
    exporter = OTLPSpanExporter(
        endpoint=endpoint,
        headers={"Authorization": f"Bearer {token}"},
        compression=Compression.NoCompression,
        timeout=5,
    )
    provider = TracerProvider(resource=Resource.create({"service.name": "vector-rag"}))
    provider.add_span_processor(BatchSpanProcessor(exporter, max_export_batch_size=64))
    return provider


def record_langfuse_span(
    provider: TracerProvider, trace: VectorTraceSummary, steps: list[VectorSpanRecord] | None = None
) -> None:
    """仅排队导出运行指标。导出失败不影响本地轨迹或当前请求。"""
    try:
        end_time = time_ns()
        start_time = end_time - trace.latency_ms * 1_000_000
        tracer = provider.get_tracer("vector_rag.langfuse")
        span = tracer.start_span(
            f"vector.{trace.kind}",
            start_time=start_time,
            attributes={
                "langfuse.observation.type": "agent" if trace.kind.startswith("agent") else "span",
                "vector.status": trace.status,
                "vector.mode": trace.mode or "",
                "gen_ai.usage.input_tokens": trace.prompt_tokens,
                "gen_ai.usage.output_tokens": trace.completion_tokens,
                "vector.tool_count": trace.tool_count,
                "vector.citation_count": trace.citation_count,
                "vector.invalid_citation_count": trace.invalid_citation_count,
            },
        )
        if trace.status == "failed":
            span.set_status(Status(StatusCode.ERROR))
        for step in steps or []:
            if step.span_name != "rag.graph_retrieve":
                continue
            child_start = min(end_time, start_time + step.start_ms * 1_000_000)
            child = tracer.start_span(
                "vector.rag.graph_retrieve",
                context=set_span_in_context(span),
                start_time=child_start,
                attributes={
                    "langfuse.observation.type": "retriever",
                    "vector.graph.candidate_count": int(step.attributes.get("candidate_count", 0)),
                    "vector.graph.seed_count": int(step.attributes.get("seed_count", 0)),
                    "vector.graph.edge_count": int(step.attributes.get("edge_count", 0)),
                    "vector.graph.new_candidate_count": int(
                        step.attributes.get("new_candidate_count", 0)
                    ),
                },
            )
            child.end(end_time=min(end_time, child_start + step.duration_ms * 1_000_000))
        span.end(end_time=end_time)
    except Exception as exc:
        log.debug("Langfuse span skipped (%s)", type(exc).__name__)
