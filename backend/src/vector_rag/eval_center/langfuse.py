"""Export content-free Vector run spans through the gateway's Langfuse connection."""

import logging
from hmac import digest
from time import time_ns

from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

from ..core.config import Settings
from .contracts import VectorTraceSummary

log = logging.getLogger(__name__)


def open_langfuse_provider(settings: Settings) -> TracerProvider | None:
    """Start an independent, batched exporter when the internal relay is configured."""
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


def record_langfuse_span(provider: TracerProvider, trace: VectorTraceSummary) -> None:
    """Queue only run metrics. Export errors leave the local trace and request intact."""
    try:
        end_time = time_ns()
        span = provider.get_tracer("vector_rag.langfuse").start_span(
            f"vector.{trace.kind}",
            start_time=end_time - trace.latency_ms * 1_000_000,
            attributes={
                "langfuse.observation.type": "agent" if trace.kind.startswith("agent") else "span",
                "vector.status": trace.status,
                "gen_ai.usage.input_tokens": trace.prompt_tokens,
                "gen_ai.usage.output_tokens": trace.completion_tokens,
                "vector.tool_count": trace.tool_count,
                "vector.citation_count": trace.citation_count,
                "vector.invalid_citation_count": trace.invalid_citation_count,
            },
        )
        if trace.status == "failed":
            span.set_status(Status(StatusCode.ERROR))
        span.end(end_time=end_time)
    except Exception as exc:
        log.debug("Langfuse span skipped (%s)", type(exc).__name__)
