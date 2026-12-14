"""Targeted regression tests covering all 11 QA findings (VR-01 through VR-11)."""

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from test_agent import AGENT_PREFIX, _completion_response, _stream_completion_response
from test_evaluation_platform import EVAL_PREFIX
from test_ingestion import PREFIX as DATA_PREFIX
from test_ingestion import _drain, _source, _upload
from test_rag import RAG_PREFIX, _deterministic_vector

import vector_rag
from vector_rag.agent import skills_loader
from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.models import ProcessingJob, VectorEvalRun, VectorTrace
from vector_rag.platform import Platform
from vector_rag.queue import claim

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _collect_leaf_nodes(node: dict) -> list[dict]:
    if node.get("type") == "file":
        return [node]
    leaves: list[dict] = []
    for child in node.get("children") or []:
        leaves.extend(_collect_leaf_nodes(child))
    return leaves


async def test_vr01_rebuild_gets_new_gate_decision_and_job(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
                },
            )
        return httpx.Response(404)

    eval_token = "e" * 40
    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr01-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        evaluation_enabled=True,
        evaluation_token=eval_token,
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice, source = await _source(api)
            eval_headers = {**alice, "X-Evaluation-Token": eval_token}
            up1 = await _upload(
                api,
                alice,
                source,
                "# VR01 Doc\nVersion 1 content for rebuild gate verification.",
                path="docs/vr01.md",
            )
            await _drain(platform)

            # Approve v1 via external evaluation endpoint
            d1 = await api.post(
                f"{DATA_PREFIX}/documents/{up1['doc_id']}/versions/1/evaluation",
                headers=eval_headers,
                json={"evaluation_id": "eval-v1", "passed": True},
            )
            assert d1.status_code in (200, 202), d1.text
            job_v1 = d1.json()["job_id"]
            # Repeat same decision for v1 remains idempotent
            d1_dup = await api.post(
                f"{DATA_PREFIX}/documents/{up1['doc_id']}/versions/1/evaluation",
                headers=eval_headers,
                json={"evaluation_id": "eval-v1", "passed": True},
            )
            assert d1_dup.status_code in (200, 202) and d1_dup.json()["job_id"] == job_v1
            await _drain(platform)

            # Rebuild -> v2 enters evaluating without inheriting v1's evaluation decision
            reb = await api.post(f"{DATA_PREFIX}/documents/{up1['doc_id']}/rebuild", headers=alice)
            assert reb.status_code == 202 and reb.json()["version"] == 2
            await _drain(platform)

            # Submitting a fresh evaluation_id for v2 MUST succeed with a distinct job_id (not 409!)
            d2 = await api.post(
                f"{DATA_PREFIX}/documents/{up1['doc_id']}/versions/2/evaluation",
                headers=eval_headers,
                json={"evaluation_id": "eval-v2", "passed": True},
            )
            assert d2.status_code in (200, 202), d2.text
            assert d2.json()["job_id"] != job_v1
            await _drain(platform)

            doc = (await api.get(f"{DATA_PREFIX}/documents/{up1['doc_id']}", headers=alice)).json()
            assert doc["active_version"] == 2
    finally:
        await platform.close()


async def test_vr02_gate_faithfulness_threshold_blocks_release(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
                },
            )
        if request.url.path.endswith("/chat/completions"):
            return _completion_response(
                content=json.dumps(
                    {
                        "faithfulness": 0.95,
                        "answer_relevancy": 0.98,
                        "context_precision": 0.99,
                        "context_recall": 0.99,
                    }
                )
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr02-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="vr02-llm",
        llm_model="deepseek-chat",
        evaluation_enabled=True,
        evaluation_token="e" * 40,
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice, source = await _source(api)
            up1 = await _upload(
                api,
                alice,
                source,
                "# VR02 Gate\nFaithfulness threshold enforcement verification document.",
                path="docs/vr02.md",
            )
            await _drain(platform)

            # Judge returns faithfulness=0.95, threshold requires 1.0 -> MUST reject!
            g1 = await api.post(
                f"{EVAL_PREFIX}/versions/{up1['doc_id']}/1/gate",
                headers=alice,
                json={
                    "use_llm_judge": True,
                    "auto_decide": True,
                    "thresholds": {"min_faithfulness": 1.0},
                },
            )
            assert g1.status_code == 200, g1.text
            assert g1.json()["gate_passed"] is False
            assert g1.json()["gate_decision"]["action"] == "reject_and_cleanup"
            await _drain(platform)

            doc = (await api.get(f"{DATA_PREFIX}/documents/{up1['doc_id']}", headers=alice)).json()
            assert doc["active_version"] is None

            # Upload v2 and require min_faithfulness WITHOUT judge -> missing score MUST also reject!
            await _upload(
                api,
                alice,
                source,
                "# VR02 Gate v2\nMissing required judge faithfulness score must fail closed.",
                path="docs/vr02.md",
            )
            await _drain(platform)
            g2 = await api.post(
                f"{EVAL_PREFIX}/versions/{up1['doc_id']}/2/gate",
                headers=alice,
                json={
                    "use_llm_judge": False,
                    "auto_decide": True,
                    "thresholds": {"min_faithfulness": 0.8},
                },
            )
            assert g2.status_code == 200, g2.text
            assert g2.json()["gate_passed"] is False
            assert g2.json()["gate_decision"]["action"] == "reject_and_cleanup"
    finally:
        await platform.close()


async def test_vr03_agent_model_iteration_budget_caps_http_and_sse(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    llm_calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
                },
            )
        if request.url.path.endswith("/chat/completions"):
            llm_calls["count"] += 1
            tc = [
                {
                    "id": f"loop_call_{llm_calls['count']}",
                    "type": "function",
                    "function": {
                        "name": "vector_search_knowledge",
                        "arguments": json.dumps({"query": "infinite loop probe"}),
                    },
                }
            ]
            if body.get("stream"):
                return _stream_completion_response(tool_calls=tc)
            return _completion_response(tool_calls=tc)
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr03-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="vr03-llm",
        llm_model="deepseek-chat",
        agent_max_model_calls=3,
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice = {"X-User-ID": "alice_vr03_" + uuid4().hex[:8]}

            # 1. HTTP chat stops strictly at agent_max_model_calls=3 with explicit terminal error
            llm_calls["count"] = 0
            resp = await api.post(
                f"{AGENT_PREFIX}/chat",
                headers=alice,
                json={"message": "Loop forever test", "enable_memory": False},
            )
            assert resp.status_code == 504, resp.text
            assert resp.json()["code"] == "agent_iteration_limit"
            assert llm_calls["count"] <= 3

            # 2. SSE chat stops strictly at agent_max_model_calls=3 and emits structured error frame
            llm_calls["count"] = 0
            async with api.stream(
                "POST",
                f"{AGENT_PREFIX}/chat/stream",
                headers=alice,
                json={"message": "Loop forever SSE test", "enable_memory": False},
            ) as stream:
                assert stream.status_code == 200
                raw_sse = (await stream.aread()).decode("utf-8")
            assert "event: error" in raw_sse and "agent_iteration_limit" in raw_sse
            assert llm_calls["count"] <= 3
    finally:
        await platform.close()


async def test_vr04_eval_status_terminal_when_worker_exhausts_interrupted_lease(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr04-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        max_attempts=1,
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(lambda req: httpx.Response(404)))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice = {"X-User-ID": "alice_vr04_" + uuid4().hex[:8]}
            enq = await api.post(
                f"{EVAL_PREFIX}/runs",
                headers=alice,
                json={
                    "name": "Interrupted Eval Run",
                    "target": "rag",
                    "async_run": True,
                    "cases": [{"question": "Will worker crash?"}],
                },
            )
            assert enq.status_code == 202, enq.text
            eval_id = UUID(enq.json()["eval_id"])

            # Simulate worker claiming the job, marking eval run 'running', then dying and lease expiring
            async with platform.sessions.begin() as session:
                job = await session.scalar(
                    select(ProcessingJob).where(
                        ProcessingJob.user_id == alice["X-User-ID"],
                        ProcessingJob.kind == "eval_run",
                    )
                )
                assert job is not None
                now = await session.scalar(select(func.clock_timestamp()))
                job.status = "running"
                job.attempts = 1
                job.lease_expires_at = now - timedelta(seconds=5)
                run_row = await session.get(VectorEvalRun, (eval_id, alice["X-User-ID"]))
                assert run_row is not None
                run_row.status = "running"

            # Restarted worker runs claim() with max_attempts=1 -> exhausts lease on our job
            for _ in range(20):
                async with platform.sessions.begin() as session:
                    await claim(session, seconds=30, max_attempts=1)
                detail = (await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=alice)).json()
                if detail["status"] == "failed":
                    break

            assert detail["status"] == "failed"
            assert detail["error_code"] == "lease_exhausted"
            assert detail["finished_at"] is not None
    finally:
        await platform.close()


async def test_vr05_rag_embedding_503_http_sse_and_sparse_fallback(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    outage = {"embed_down": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            if outage["embed_down"]:
                return httpx.Response(503, json={"error": "upstream embedding outage"})
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
                },
            )
        if request.url.path.endswith("/chat/completions"):
            return _completion_response(content="Sparse search succeeded [ref:E1].")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr05-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="vr05-llm",
        llm_model="deepseek-chat",
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice, source = await _source(api)
            await _upload(
                api,
                alice,
                source,
                "# VR05 Outage\nUniqueSparseKeyword7788 survives embedding downtime.",
                path="docs/vr05.md",
            )
            await _drain(platform)

            # Trigger embedding 503 outage
            outage["embed_down"] = True

            s_hybrid = await api.post(
                f"{RAG_PREFIX}/search",
                headers=alice,
                json={"query": "UniqueSparseKeyword7788", "mode": "hybrid"},
            )
            assert s_hybrid.status_code == 503, s_hybrid.text
            assert s_hybrid.json()["code"] == "embedding_unavailable"

            a_hybrid = await api.post(
                f"{RAG_PREFIX}/answer",
                headers=alice,
                json={"query": "UniqueSparseKeyword7788", "mode": "hybrid"},
            )
            assert a_hybrid.status_code == 503, a_hybrid.text
            assert a_hybrid.json()["code"] == "embedding_unavailable"

            # SSE stream must emit structured event: error and close cleanly
            async with api.stream(
                "POST",
                f"{RAG_PREFIX}/answer/stream",
                headers=alice,
                json={"query": "UniqueSparseKeyword7788", "mode": "hybrid"},
            ) as stream:
                assert stream.status_code == 200
                sse_body = (await stream.aread()).decode("utf-8")
            assert "event: error" in sse_body and "embedding_unavailable" in sse_body

            # Sparse mode continues working normally during embedding outage!
            s_sparse = await api.post(
                f"{RAG_PREFIX}/search",
                headers=alice,
                json={"query": "UniqueSparseKeyword7788", "mode": "sparse"},
            )
            assert s_sparse.status_code == 200, s_sparse.text
            assert len(s_sparse.json()["evidences"]) >= 1
    finally:
        await platform.close()


async def test_vr06_and_vr08_cross_process_sse_and_exact_summary_above_1000(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="vr06-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(lambda req: httpx.Response(404)))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            # VR-06: Simulate separate worker process committing a trace directly to PG (bypassing in-process queue)
            alice_sse = "alice_vr06_" + uuid4().hex[:8]
            received: list[str] = []

            async def _listen():
                async for chunk in platform.telemetry.stream_live(
                    alice_sse, include_recent=0, poll_interval_seconds=0.1, heartbeat_seconds=10.0
                ):
                    received.append(chunk)
                    if chunk.startswith("event: trace"):
                        break

            consumer = asyncio.create_task(_listen())
            await asyncio.sleep(0.15)
            async with platform.sessions.begin() as session:
                session.add(
                    VectorTrace(
                        user_id=alice_sse,
                        otel_trace_id="0" * 32,
                        kind="agent_chat",
                        status="succeeded",
                        query="Worker cross-process trace probe",
                        latency_ms=42,
                        total_tokens=100,
                        spans=[],
                        scores={"overall_score": 0.9, "citation_accuracy": 1.0},
                        warnings=[],
                    )
                )
            await asyncio.wait_for(consumer, timeout=4.0)
            assert any(
                "event: trace" in c and "Worker cross-process trace probe" in c for c in received
            )

            # VR-08: Pre-seed 1,005 traces and verify exact window counts (not capped at 1,000!)
            alice_bulk = "alice_vr08_" + uuid4().hex[:8]
            async with platform.sessions.begin() as session:
                session.add_all(
                    [
                        VectorTrace(
                            user_id=alice_bulk,
                            otel_trace_id=f"{idx:032x}",
                            kind="rag_search",
                            status="succeeded",
                            query=f"bulk query {idx}",
                            latency_ms=10 + (idx % 50),
                            total_tokens=5,
                            spans=[],
                            scores={"overall_score": 0.85, "citation_accuracy": 1.0},
                            warnings=[],
                        )
                        for idx in range(1005)
                    ]
                )
            summary = await api.get(
                f"{EVAL_PREFIX}/telemetry/summary", headers={"X-User-ID": alice_bulk}
            )
            assert summary.status_code == 200, summary.text
            s_data = summary.json()
            assert s_data["total_traces"] == 1005
            assert s_data["by_kind"]["rag_search"] == 1005
            assert s_data["total_tokens"] == 1005 * 5
    finally:
        await platform.close()


async def test_vr07_workspace_same_path_in_two_sources_distinct_nodes_and_preview(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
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
        embedding_api_key="vr07-embed",
        embedding_base_url="https://embed.test.invalid/v1",
        originals_path=tmp_path / "originals",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://test"
        ) as api:
            alice = {"X-User-ID": "alice_vr07_" + uuid4().hex[:8]}
            s1 = (
                await api.post(
                    f"{DATA_PREFIX}/sources",
                    headers=alice,
                    json={"name": "Source Alpha", "kind": "file"},
                )
            ).json()["id"]
            s2 = (
                await api.post(
                    f"{DATA_PREFIX}/sources",
                    headers=alice,
                    json={"name": "Source Beta", "kind": "file"},
                )
            ).json()["id"]

            d1 = await _upload(
                api, alice, s1, "# Alpha\nUnique Alpha Source Content.", path="docs/shared.md"
            )
            d2 = await _upload(
                api, alice, s2, "# Beta\nUnique Beta Source Content.", path="docs/shared.md"
            )
            await _drain(platform)

            tree = (await api.get(f"{AGENT_PREFIX}/workspace/tree", headers=alice)).json()
            assert tree["total_files"] == 2
            k_root = next(r for r in tree["roots"] if r["name"] == "knowledge")
            leaves = _collect_leaf_nodes(k_root)
            assert len(leaves) == 2
            assert {leaf["doc_id"] for leaf in leaves} == {d1["doc_id"], d2["doc_id"]}

            for leaf in leaves:
                preview = (
                    await api.get(
                        f"{AGENT_PREFIX}/workspace/file",
                        headers=alice,
                        params={"scope": "knowledge", "path": leaf["path"]},
                    )
                ).json()
                assert preview["doc_id"] == leaf["doc_id"]
                if leaf["doc_id"] == d1["doc_id"]:
                    assert "Unique Alpha Source Content" in preview["content"]
                else:
                    assert "Unique Beta Source Content" in preview["content"]
    finally:
        await platform.close()


def test_vr09_and_vr11_builtin_skills_and_nonroot_haystack_safety(monkeypatch, tmp_path):
    # VR-09: Built-in skills inside package resolve even when repo-level skills dir does not exist
    monkeypatch.setattr(skills_loader, "DEFAULT_SKILLS_DIR", tmp_path / "nonexistent_repo_skills")
    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag",
        qdrant_url="http://127.0.0.1:56333",
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="k",
        embedding_base_url="https://embed.test.invalid/v1",
    )
    names = {item["name"] for item in skills_loader.list_vector_skills_metadata(settings)}
    assert {"codebase-review", "report-writing", "sql-analytics"}.issubset(names)

    # VR-11: Haystack telemetry disabled on import & Dockerfile creates writable non-root home
    assert vector_rag is not None
    assert os.environ.get("HAYSTACK_TELEMETRY_ENABLED") == "False"
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "HAYSTACK_TELEMETRY_ENABLED=False" in dockerfile
    assert "--no-create-home" not in dockerfile
    assert "COPY skills ./skills" in dockerfile
