"""Targeted regression tests for deep system audit findings RT-01 through RT-08."""

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_agent import AGENT_PREFIX, _completion_response
from test_evaluation_platform import EVAL_PREFIX
from test_ingestion import PREFIX as DATA_PREFIX
from test_ingestion import _drain, _source, _upload
from test_rag import _deterministic_vector

from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.models import Document, DocVersion, ProcessingJob, VectorTrace
from vector_rag.platform import Platform


def _collect_leaves(nodes: list[dict]) -> list[dict]:
    leaves: list[dict] = []
    for node in nodes:
        if node.get("type") == "file":
            leaves.append(node)
        elif node.get("type") == "dir":
            leaves.extend(_collect_leaves(node.get("children", [])))
    return leaves


@pytest.fixture
async def deep_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    state = {
        "embed_fail": False,
        "llm_calls": 0,
        "subagent_loop": False,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content)
        if path.endswith("/embeddings"):
            if state["embed_fail"]:
                return httpx.Response(503, json={"error": {"message": "embedding unavailable"}})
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
        if path.endswith("/chat/completions"):
            state["llm_calls"] += 1
            messages = body["messages"]
            msgs_str = json.dumps(messages, ensure_ascii=False)
            if state["subagent_loop"]:
                if "Vector Knowledge Researcher" in msgs_str:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": f"sub_tc_{state['llm_calls']}",
                                "type": "function",
                                "function": {
                                    "name": "vector_search_knowledge",
                                    "arguments": json.dumps({"query": "looping query"}),
                                },
                            }
                        ]
                    )
                return _completion_response(
                    tool_calls=[
                        {
                            "id": f"parent_tc_{state['llm_calls']}",
                            "type": "function",
                            "function": {
                                "name": "vector_delegate_subagent",
                                "arguments": json.dumps(
                                    {
                                        "specialist": "knowledge_researcher",
                                        "task": "Research looping topic thoroughly",
                                    }
                                ),
                            },
                        }
                    ]
                )
            return _completion_response(content="Vector uses PostgreSQL 16 and Qdrant [ref:E1].")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="deep-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="deep-llm-key",
        llm_model="deepseek-chat",
        originals_path=tmp_path / "originals",
        evaluation_enabled=True,
        evaluation_token="deep-eval-secret-token-at-least-32-bytes-long",
        agent_max_model_calls=4,
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)),
            base_url="http://test",
        ) as client:
            yield platform, client, state
    finally:
        await platform.close()


async def test_rt01_gate_cannot_overwrite_accepted_decision_before_projection(deep_env):
    platform, api, _ = deep_env
    user, src = await _source(api)
    up = await _upload(
        api,
        user,
        src,
        b"# RT-01 Gate\nVector uses PostgreSQL 16 and Qdrant.\n",
        path="rt01.md",
    )
    doc_id = up["doc_id"]
    await _drain(platform)

    # Version 1 is now evaluating; submit external approval decision (enqueues project, not drained yet)
    ext = await api.post(
        f"{DATA_PREFIX}/documents/{doc_id}/versions/1/evaluation",
        headers={**user, "X-Evaluation-Token": "deep-eval-secret-token-at-least-32-bytes-long"},
        json={"evaluation_id": "manual-approve-v1", "passed": True},
    )
    assert ext.status_code == 202, ext.text

    # Automated version gate with auto_decide=True MUST be rejected with 409 evaluation_conflict
    gate = await api.post(
        f"{EVAL_PREFIX}/versions/{doc_id}/1/gate",
        headers=user,
        json={
            "auto_decide": True,
            "cases": [
                {
                    "question": "Force fail case",
                    "expected_keywords": ["definitely_missing_keyword_xyz"],
                }
            ],
        },
    )
    assert gate.status_code == 409, gate.text
    assert gate.json().get("code") == "evaluation_conflict"

    # Drain worker: only the authorized publish runs, lineage and active_version stay consistent
    await _drain(platform)
    async with platform.sessions() as session:
        doc = await session.get(Document, (UUID(doc_id), user["X-User-ID"]))
        ver = await session.get(DocVersion, (user["X-User-ID"], UUID(doc_id), 1))
        assert doc is not None and doc.active_version == 1
        assert ver is not None and ver.status == "published"
        assert ver.provenance["evaluation"]["passed"] is True
        assert ver.provenance["evaluation"]["evaluation_id"] == "manual-approve-v1"


async def test_rt02_delegated_subagent_shares_parent_model_call_budget(deep_env):
    _, api, state = deep_env
    user = {"X-User-ID": "rt02_" + uuid4().hex[:8]}
    state["subagent_loop"] = True
    state["llm_calls"] = 0

    resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Delegate to knowledge researcher to investigate architecture",
            "mode": "auto",
            "enable_subagents": True,
            "enable_memory": False,
        },
    )
    assert resp.status_code == 504, resp.text
    assert resp.json().get("code") == "agent_iteration_limit"
    assert state["llm_calls"] <= 4


async def test_rt03_sse_same_timestamp_batch_no_replay_and_late_commit(deep_env):
    platform, _, _ = deep_env

    # 1) Large same-timestamp batch (75 rows with identical created_at)
    u1 = "rt03_batch_" + uuid4().hex[:8]
    stream1 = platform.telemetry.stream_live(u1, include_recent=0, poll_interval_seconds=0.05)

    async def _consume(gen, target_count: int, timeout_s: float = 10.0) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []
        async with asyncio.timeout(timeout_s):
            async for raw in gen:
                ev_type = ""
                data = {}
                for line in raw.strip().splitlines():
                    if line.startswith("event:"):
                        ev_type = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        data = json.loads(line.split(":", 1)[1].strip())
                if ev_type != "heartbeat":
                    events.append((ev_type, data))
                if len(events) >= target_count:
                    break
        await gen.aclose()
        return events

    same_ts = datetime.now(timezone.utc)
    consumer = asyncio.create_task(_consume(stream1, 75))
    await asyncio.sleep(0.15)
    async with platform.sessions.begin() as session:
        for i in range(75):
            session.add(
                VectorTrace(
                    user_id=u1,
                    otel_trace_id=uuid4().hex,
                    kind="rag_search",
                    status="succeeded",
                    query=f"batch-{i}",
                    latency_ms=10,
                    created_at=same_ts,
                )
            )
    received = await consumer
    ids = {ev[1]["trace_id"] for ev in received if ev[0] == "trace"}
    assert len(ids) == 75

    # 2) include_recent=1 must NOT replay historical same-timestamp siblings
    u2 = "rt03_snap_" + uuid4().hex[:8]
    hist_ts = datetime.now(timezone.utc)
    async with platform.sessions.begin() as session:
        for i in range(5):
            session.add(
                VectorTrace(
                    user_id=u2,
                    otel_trace_id=uuid4().hex,
                    kind="rag_search",
                    status="succeeded",
                    query=f"hist-{i}",
                    latency_ms=5,
                    created_at=hist_ts,
                )
            )
    stream2 = platform.telemetry.stream_live(u2, include_recent=1, poll_interval_seconds=0.05)
    consumer2 = asyncio.create_task(_consume(stream2, 2))
    await asyncio.sleep(0.15)
    async with platform.sessions.begin() as session:
        session.add(
            VectorTrace(
                user_id=u2,
                otel_trace_id=uuid4().hex,
                kind="rag_search",
                status="succeeded",
                query="brand-new-after-sub",
                latency_ms=5,
                created_at=hist_ts + timedelta(milliseconds=5),
            )
        )
    ev2 = await consumer2
    assert ev2[0][0] == "snapshot" and len(ev2[0][1]["traces"]) == 1
    assert ev2[1][0] == "trace" and ev2[1][1]["query"] == "brand-new-after-sub"

    # 3) Late-committing transaction with earlier created_at is still delivered
    u3 = "rt03_late_" + uuid4().hex[:8]
    stream3 = platform.telemetry.stream_live(u3, include_recent=0, poll_interval_seconds=0.05)
    consumer3 = asyncio.create_task(_consume(stream3, 2))
    await asyncio.sleep(0.15)
    now_ts = datetime.now(timezone.utc)
    late_session = platform.sessions()
    await late_session.__aenter__()
    try:
        late_session.add(
            VectorTrace(
                user_id=u3,
                otel_trace_id=uuid4().hex,
                kind="rag_search",
                status="succeeded",
                query="late-commit-earlier-ts",
                latency_ms=5,
                created_at=now_ts - timedelta(seconds=2),
            )
        )
        await late_session.flush()
        # Commit a newer trace first so watermark advances
        async with platform.sessions.begin() as fast_session:
            fast_session.add(
                VectorTrace(
                    user_id=u3,
                    otel_trace_id=uuid4().hex,
                    kind="rag_search",
                    status="succeeded",
                    query="fast-commit-newer-ts",
                    latency_ms=5,
                    created_at=now_ts,
                )
            )
        await asyncio.sleep(0.15)
        await late_session.commit()
    finally:
        await late_session.__aexit__(None, None, None)

    ev3 = await consumer3
    queries3 = {ev[1]["query"] for ev in ev3 if ev[0] == "trace"}
    assert queries3 == {"fast-commit-newer-ts", "late-commit-earlier-ts"}


async def test_rt04_telemetry_summary_snapshot_consistent_under_concurrent_writes(deep_env):
    platform, _, _ = deep_env
    uid = "rt04_" + uuid4().hex[:8]
    stop = asyncio.Event()

    async def writer():
        try:
            for i in range(40):
                async with platform.sessions.begin() as session:
                    session.add(
                        VectorTrace(
                            user_id=uid,
                            otel_trace_id=uuid4().hex,
                            kind="rag_search" if i % 2 == 0 else "agent_chat",
                            status="succeeded" if i % 3 else "failed",
                            query=f"q-{i}",
                            latency_ms=10 + i,
                        )
                    )
                await asyncio.sleep(0.005)
        finally:
            stop.set()

    writer_task = asyncio.create_task(writer())
    checks = 0
    while not stop.is_set() or checks < 10:
        summary = await platform.telemetry.summary(uid, window_hours=24)
        assert summary.total_traces == sum(summary.by_kind.values())
        assert summary.total_traces == sum(summary.by_status.values())
        checks += 1
        if stop.is_set():
            break
        await asyncio.sleep(0.005)
    await writer_task


async def test_rt05_workspace_file_and_directory_name_collision(deep_env):
    platform, api, _ = deep_env
    # Disable evaluation gate for direct publish
    platform.settings.evaluation_enabled = False
    user, src = await _source(api)
    await _upload(api, user, src, b"# Root policies file\n", path="policies.md")
    await _upload(api, user, src, b"# Nested policies readme\n", path="policies.md/readme.md")
    await _drain(platform)

    tree_resp = await api.get(
        f"{AGENT_PREFIX}/workspace/tree", headers=user, params={"scope": "knowledge"}
    )
    assert tree_resp.status_code == 200, tree_resp.text
    tree = tree_resp.json()
    assert tree["total_files"] == 2
    leaves = _collect_leaves(tree["roots"])
    leaf_paths = {leaf["path"] for leaf in leaves}
    assert leaf_paths == {"policies.md", "policies.md/readme.md"}

    for p, expected in (
        ("policies.md", "Root policies file"),
        ("policies.md/readme.md", "Nested policies readme"),
    ):
        r = await api.get(
            f"{AGENT_PREFIX}/workspace/file",
            headers=user,
            params={"scope": "knowledge", "path": p},
        )
        assert r.status_code == 200, r.text
        assert expected in r.json()["content"]


async def test_rt06_workspace_literal_sources_uuid_path_readable(deep_env):
    platform, api, _ = deep_env
    platform.settings.evaluation_enabled = False
    user, src = await _source(api)
    literal_path = f"sources/{uuid4()}/guide.md"
    await _upload(api, user, src, b"# Literal sources namespace guide\n", path=literal_path)
    await _drain(platform)

    tree_resp = await api.get(
        f"{AGENT_PREFIX}/workspace/tree", headers=user, params={"scope": "knowledge"}
    )
    assert tree_resp.status_code == 200, tree_resp.text
    leaves = _collect_leaves(tree_resp.json()["roots"])
    assert len(leaves) == 1
    node_path = leaves[0]["path"]
    assert node_path == literal_path

    file_resp = await api.get(
        f"{AGENT_PREFIX}/workspace/file",
        headers=user,
        params={"scope": "knowledge", "path": node_path},
    )
    assert file_resp.status_code == 200, file_resp.text
    assert "Literal sources namespace guide" in file_resp.json()["content"]


async def test_rt07_rebuilt_version_strips_quarantine_and_allows_retry(deep_env):
    platform, api, state = deep_env
    platform.settings.evaluation_enabled = False
    user, src = await _source(api)
    up = await _upload(api, user, src, b"# Clean rebuild doc\nHello Vector.\n", path="rt07.md")
    doc_id = up["doc_id"]
    await _drain(platform)

    # Mark v1 with legacy quarantined_private_key flag and drop v1 vectors so v2 must re-embed
    async with platform.sessions.begin() as session:
        v1 = await session.get(DocVersion, (user["X-User-ID"], UUID(doc_id), 1))
        assert v1 is not None
        v1.provenance = {**(v1.provenance or {}), "quarantined_private_key": True}
    await platform.vectors.delete(user["X-User-ID"], UUID(doc_id))

    # Rebuild v2 while Embedding is down so v2 job fails transiently
    state["embed_fail"] = True
    platform.settings.max_attempts = 1
    rebuilt = await api.post(f"{DATA_PREFIX}/documents/{doc_id}/rebuild", headers=user)
    assert rebuilt.status_code == 202, rebuilt.text
    job_id = rebuilt.json()["job_id"]
    await _drain(platform)

    failed_job = await api.get(f"{DATA_PREFIX}/jobs/{job_id}", headers=user)
    assert failed_job.status_code == 200 and failed_job.json()["status"] == "failed"

    # Recover Embedding and manually retry v2 job -> MUST succeed (202, not 409)
    state["embed_fail"] = False
    retried = await api.post(f"{DATA_PREFIX}/jobs/{job_id}/retry", headers=user)
    assert retried.status_code == 202, retried.text
    await _drain(platform)

    ok_job = await api.get(f"{DATA_PREFIX}/jobs/{job_id}", headers=user)
    assert ok_job.status_code == 200 and ok_job.json()["status"] == "succeeded"


async def test_rt08_successful_eval_retry_clears_prior_error_code(deep_env):
    platform, api, state = deep_env
    platform.settings.evaluation_enabled = False
    platform.settings.max_attempts = 1
    user, src = await _source(api)
    await _upload(api, user, src, b"# Eval retry doc\nVector uses Qdrant.\n", path="rt08.md")
    await _drain(platform)

    # Enqueue async eval run and fail it due to Embedding 503
    state["embed_fail"] = True
    created = await api.post(
        f"{EVAL_PREFIX}/runs",
        headers=user,
        json={
            "name": "rt08-retry-eval",
            "target": "rag",
            "async_run": True,
            "cases": [
                {"question": "What vector DB does Vector use?", "expected_keywords": ["Qdrant"]}
            ],
        },
    )
    assert created.status_code == 202, created.text
    eval_id = created.json()["eval_id"]
    await _drain(platform)

    failed_detail = await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=user)
    assert failed_detail.status_code == 200
    assert failed_detail.json()["status"] == "failed"
    assert failed_detail.json()["error_code"] == "embedding_unavailable"

    # Find the failed eval_run job and retry after Embedding recovers
    async with platform.sessions() as session:
        job_id = await session.scalar(
            select(ProcessingJob.id).where(
                ProcessingJob.user_id == user["X-User-ID"],
                ProcessingJob.kind == "eval_run",
            )
        )
    assert job_id is not None

    state["embed_fail"] = False
    retried = await api.post(f"{DATA_PREFIX}/jobs/{job_id}/retry", headers=user)
    assert retried.status_code == 202, retried.text
    await _drain(platform)

    ok_detail = await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=user)
    assert ok_detail.status_code == 200, ok_detail.text
    assert ok_detail.json()["status"] == "succeeded"
    assert ok_detail.json()["error_code"] is None
