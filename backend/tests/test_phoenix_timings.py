"""验证 Phoenix 展示的时间来自实际请求和步骤计时。"""

from unittest.mock import Mock

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from vector_rag.eval_center.contracts import VectorSpanRecord
from vector_rag.eval_center.telemetry import VectorTelemetryHub


def test_export_recorded_latency_and_child_offsets():
    platform = Mock()
    platform.settings.telemetry_enabled = False
    platform.settings.langfuse_relay_endpoint = None
    hub = VectorTelemetryHub(platform)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    hub._otel_tracer = provider.get_tracer("test")
    try:
        hub._emit_otel(
            kind="agent_stream",
            status="succeeded",
            query="question",
            answer="answer",
            latency_ms=1300,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            scores={},
            spans=[
                VectorSpanRecord(
                    span_name="lookup", component="tool", start_ms=100, duration_ms=250
                ),
                VectorSpanRecord(
                    span_name="reply", component="model", start_ms=350, duration_ms=1000
                ),
            ],
        )
        lookup, reply, root = exporter.get_finished_spans()
        assert root.end_time - root.start_time == 1_300_000_000
        assert lookup.parent.span_id == root.context.span_id
        assert lookup.start_time - root.start_time == 100_000_000
        assert lookup.end_time - lookup.start_time == 250_000_000
        assert reply.start_time == lookup.end_time
        assert reply.end_time == root.end_time
    finally:
        provider.shutdown()
