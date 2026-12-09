"""Integration tests for Vector Evaluation Platform (Ragas), Real-Time Telemetry SSE, OTLP/Phoenix, and Release Gate."""

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from test_agent import AGENT_PREFIX, _completion_response, _stream_completion_response
from test_ingestion import _drain, _source, _upload
from test_rag import RAG_PREFIX, _deterministic_vector

from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.platform import Platform

EVAL_PREFIX = "/v1/eval"


@pytest.fixture
async def eval_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip(
            "Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL to run eval integration tests"
        )

    otlp_batches: list[bytes] = []

    class OTLPHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            otlp_batches.append(self.rfile.read(length))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

    otlp_server = ThreadingHTTPServer(("127.0.0.1", 0), OTLPHandler)
    otlp_port = otlp_server.server_address[1]
    threading.Thread(target=otlp_server.serve_forever, daemon=True).start()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content)
        if path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(body["input"])
                    ]
                },
            )
        if path.endswith("/chat/completions"):
            msgs_str = json.dumps(body["messages"], ensure_ascii=False)
            if "strict Ragas evaluation judge" in msgs_str:
                return _completion_response(
                    content=json.dumps(
                        {
                            "faithfulness": 0.94,
                            "answer_relevancy": 0.91,
                            "context_precision": 0.89,
                            "context_recall": 0.92,
                        }
                    )
                )
            if body.get("stream"):
                is_rag = "enterprise knowledge and code retrieval assistant" in msgs_str
                if not is_rag and not any(m.get("role") == "tool" for m in body["messages"]):
                    return _stream_completion_response(
                        tool_calls=[
                            {
                                "id": "ev_stream_rag",
                                "type": "function",
                                "function": {
                                    "name": "vector_search_knowledge",
                                    "arguments": json.dumps(
                                        {"query": "Vector telemetry OTLP Phoenix"}
                                    ),
                                },
                            }
                        ]
                    )
                return _stream_completion_response(
                    content_parts=[
                        "Vector exports OpenInference spans ",
                        "to Arize Phoenix [ref:E1].",
                    ]
                )
            if "enterprise knowledge and code retrieval assistant" in msgs_str:
                return _completion_response(
                    content="Vector exports OpenInference OTLP spans to Arize Phoenix [ref:E1]."
                )
            if not any(m.get("role") == "tool" for m in body["messages"]):
                return _completion_response(
                    tool_calls=[
                        {
                            "id": "ev_agent_rag",
                            "type": "function",
                            "function": {
                                "name": "vector_search_knowledge",
                                "arguments": json.dumps({"query": "Vector telemetry OTLP Phoenix"}),
                            },
                        }
                    ]
                )
            return _completion_response(
                content="Vector records PostgreSQL traces and exports OTLP to Phoenix [ref:E1]."
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="eval-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="eval-llm-key",
        llm_model="deepseek-chat",
        phoenix_collector_endpoint=f"http://127.0.0.1:{otlp_port}/v1/traces",
        phoenix_project_name="vector-test",
        originals_path=tmp_path / "originals",
        external_db_cidrs="127.0.0.1/32",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)),
            base_url="http://test",
        ) as client:
            yield platform, client, otlp_batches
    finally:
        await platform.close()
        otlp_server.shutdown()


async def test_eval_capabilities_full_link_traces_and_phoenix_otlp(eval_env):
    platform, api, otlp_batches = eval_env
    alice, source = await _source(api)
    bob = {"X-User-ID": "bob_eval_" + uuid4().hex[:8]}

    await _upload(
        api,
        alice,
        source,
        "# Vector Telemetry\nVector records PostgreSQL traces and exports OpenInference OTLP spans to Arize Phoenix.",
        path="docs/telemetry.md",
    )
    await _drain(platform)

    caps = await api.get(f"{EVAL_PREFIX}/capabilities", headers=alice)
    assert caps.status_code == 200, caps.text
    c_data = caps.json()
    assert c_data["telemetry_enabled"] is True
    assert c_data["phoenix_enabled"] is True
    assert c_data["ragas_version"]
    assert "faithfulness" in c_data["metrics"]

    # Execute RAG search, RAG answer, RAG stream, Agent chat, Agent stream
    assert (
        await api.post(
            f"{RAG_PREFIX}/search", headers=alice, json={"query": "Vector telemetry OTLP Phoenix"}
        )
    ).status_code == 200
    assert (
        await api.post(
            f"{RAG_PREFIX}/answer", headers=alice, json={"query": "Vector telemetry OTLP Phoenix"}
        )
    ).status_code == 200
    async with api.stream(
        "POST",
        f"{RAG_PREFIX}/answer/stream",
        headers=alice,
        json={"query": "Vector telemetry OTLP Phoenix"},
    ) as r_stream:
        assert r_stream.status_code == 200
        await r_stream.aread()
    assert (
        await api.post(
            f"{AGENT_PREFIX}/chat",
            headers=alice,
            json={"message": "How does Vector export telemetry?", "enable_memory": False},
        )
    ).status_code == 200
    async with api.stream(
        "POST",
        f"{AGENT_PREFIX}/chat/stream",
        headers=alice,
        json={"message": "Stream how Vector exports telemetry?", "enable_memory": False},
    ) as a_stream:
        assert a_stream.status_code == 200
        await a_stream.aread()

    traces_resp = await api.get(f"{EVAL_PREFIX}/telemetry/traces", headers=alice)
    assert traces_resp.status_code == 200
    traces = traces_resp.json()
    kinds = {t["kind"] for t in traces}
    assert {"rag_search", "rag_answer", "rag_stream", "agent_chat", "agent_stream"}.issubset(kinds)

    # Inspect RAG answer span waterfall
    rag_trace_id = next(t["trace_id"] for t in traces if t["kind"] == "rag_answer")
    detail = await api.get(f"{EVAL_PREFIX}/telemetry/traces/{rag_trace_id}", headers=alice)
    assert detail.status_code == 200
    span_names = [s["span_name"] for s in detail.json()["spans"]]
    assert "rag.qdrant_retrieve" in span_names
    assert "rag.pg_visibility_hydrate" in span_names
    assert "rag.llm_generate" in span_names
    assert "rag.citation_verify" in span_names

    # Live KPI summary
    summary = await api.get(f"{EVAL_PREFIX}/telemetry/summary", headers=alice)
    assert summary.status_code == 200
    s_data = summary.json()
    assert s_data["total_traces"] >= 5
    assert s_data["success_rate"] > 0.0
    assert s_data["avg_citation_accuracy"] > 0.0
    assert s_data["total_tokens"] > 0

    # Cross-user isolation
    assert (await api.get(f"{EVAL_PREFIX}/telemetry/traces", headers=bob)).json() == []
    assert (
        await api.get(f"{EVAL_PREFIX}/telemetry/traces/{rag_trace_id}", headers=bob)
    ).status_code == 404

    # Force flush OTel provider -> verify Arize Phoenix OTLP endpoint received real trace payloads
    platform.telemetry._otel_provider.force_flush(timeout_millis=5000)
    assert len(otlp_batches) >= 1


async def test_realtime_telemetry_sse_stream_pushes_live_traces(eval_env):
    platform, api, _ = eval_env
    alice, source = await _source(api)
    await _upload(api, alice, source, "# Live\nReal-time SSE telemetry test.", path="docs/live.md")
    await _drain(platform)

    received: list[str] = []

    async def consume_one():
        async for chunk in platform.telemetry.stream_live(alice["X-User-ID"], include_recent=0):
            received.append(chunk)
            if chunk.startswith("event: trace"):
                break

    consumer = asyncio.create_task(consume_one())
    await asyncio.sleep(0.05)
    resp = await api.post(
        f"{RAG_PREFIX}/search", headers=alice, json={"query": "Real-time SSE telemetry"}
    )
    assert resp.status_code == 200
    await asyncio.wait_for(consumer, timeout=5.0)
    assert any("event: trace" in c and "Real-time SSE telemetry" in c for c in received)


async def test_ragas_sync_and_async_evaluation_runs_with_llm_judge(eval_env):
    platform, api, _ = eval_env
    alice, source = await _source(api)
    bob = {"X-User-ID": "bob_ragas_" + uuid4().hex[:8]}

    await _upload(
        api,
        alice,
        source,
        "# Phoenix\nVector exports OpenInference OTLP spans to Arize Phoenix for real-time tracing.",
        path="docs/phoenix.md",
    )
    await _drain(platform)

    # 1. Synchronous Ragas + LLM-as-a-Judge evaluation
    sync_resp = await api.post(
        f"{EVAL_PREFIX}/runs",
        headers=alice,
        json={
            "name": "Phoenix Ragas Judge Run",
            "target": "rag",
            "use_llm_judge": True,
            "cases": [
                {
                    "question": "How does Vector export traces to Arize Phoenix?",
                    "ground_truth": "Vector exports OpenInference OTLP spans to Arize Phoenix.",
                    "expected_keywords": ["OpenInference", "Phoenix"],
                }
            ],
            "thresholds": {"min_overall_score": 0.7, "min_faithfulness": 0.8},
        },
    )
    assert sync_resp.status_code == 200, sync_resp.text
    s_body = sync_resp.json()
    assert s_body["status"] == "succeeded"
    assert s_body["gate_passed"] is True
    assert s_body["metrics"]["faithfulness"] == 0.94
    assert s_body["metrics"]["answer_relevancy"] == 0.91
    assert s_body["metrics"]["pass_rate"] == 1.0
    assert s_body["samples"][0]["trace_id"] is not None

    # 2. Async PG SKIP LOCKED queued evaluation
    async_resp = await api.post(
        f"{EVAL_PREFIX}/runs",
        headers=alice,
        json={
            "name": "Queued Agent Eval",
            "target": "agent",
            "async_run": True,
            "use_llm_judge": False,
            "cases": [
                {"question": "How does Vector trace to Phoenix?", "expected_keywords": ["Phoenix"]}
            ],
        },
    )
    assert async_resp.status_code == 202, async_resp.text
    eval_id = async_resp.json()["eval_id"]
    assert async_resp.json()["status"] == "pending"

    await _drain(platform)
    detail = await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=alice)
    assert detail.status_code == 200
    assert detail.json()["status"] == "succeeded"
    assert detail.json()["gate_passed"] is True

    # Cross-user isolation
    assert (await api.get(f"{EVAL_PREFIX}/runs", headers=bob)).json() == []
    assert (await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=bob)).status_code == 404


async def test_version_release_gate_publishes_pass_and_rejects_fail(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(body["input"])
                    ]
                },
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="gate-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        evaluation_enabled=True,
        evaluation_token="e" * 40,
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)),
            base_url="http://test",
        ) as api:
            alice, source = await _source(api)
            up1 = await _upload(
                api,
                alice,
                source,
                "# Gate v1\nVector enforces deterministic Ragas quality gates before publishing.",
                path="docs/gated.md",
            )
            await _drain(platform)

            # Still in 'evaluating' -> NOT visible in RAG search yet!
            before = await api.post(
                f"{RAG_PREFIX}/search",
                headers=alice,
                json={"query": "deterministic Ragas quality gates"},
            )
            assert before.json()["evidences"] == []

            # Run automated version gate -> passes & enqueues publication
            g1 = await api.post(
                f"{EVAL_PREFIX}/versions/{up1['doc_id']}/1/gate",
                headers=alice,
                json={"auto_decide": True},
            )
            assert g1.status_code == 200, g1.text
            assert g1.json()["gate_passed"] is True
            assert g1.json()["gate_decision"]["action"] == "publish"
            await _drain(platform)

            # Now v1 IS published and searchable!
            after = await api.post(
                f"{RAG_PREFIX}/search",
                headers=alice,
                json={"query": "deterministic Ragas quality gates"},
            )
            assert len(after.json()["evidences"]) >= 1
            assert after.json()["evidences"][0]["version"] == 1

            # Upload v2 -> enters 'evaluating' -> force gate rejection with unmet requirement
            await _upload(
                api,
                alice,
                source,
                "# Gate v2\nIncomplete draft missing required compliance clauses.",
                path="docs/gated.md",
            )
            await _drain(platform)
            g2 = await api.post(
                f"{EVAL_PREFIX}/versions/{up1['doc_id']}/2/gate",
                headers=alice,
                json={
                    "auto_decide": True,
                    "cases": [
                        {
                            "question": "Check ISO-27001 compliance clause",
                            "expected_keywords": ["ISO-27001", "SOC2", "audit_passed"],
                        }
                    ],
                    "thresholds": {"min_overall_score": 0.9},
                },
            )
            assert g2.status_code == 200, g2.text
            assert g2.json()["gate_passed"] is False
            assert g2.json()["gate_decision"]["action"] == "reject_and_cleanup"
            await _drain(platform)

            # v1 MUST remain active and searchable, v2 never leaks!
            still_v1 = await api.post(
                f"{RAG_PREFIX}/search",
                headers=alice,
                json={"query": "deterministic Ragas quality gates"},
            )
            assert {e["version"] for e in still_v1.json()["evidences"]} == {1}
    finally:
        await platform.close()
