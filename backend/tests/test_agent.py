"""Unit and live PG+Qdrant integration tests for Vector Agent (Agno-backed)."""

import json
import os
import time
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from test_ingestion import PREFIX, _drain, _source, _upload
from test_rag import _deterministic_vector

from vector_rag.agent.contracts import VectorAgentChatRequest
from vector_rag.agent.os_app import create_agent_os_app
from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.models import SQLAudit
from vector_rag.platform import Platform

AGENT_PREFIX = "/v1/agent"


def _grounding_response(body):
    """给工具流程测试提供独立的证据核验响应，避免把核验请求当成新一轮对话。"""
    if "Check the candidate answer" not in (body["messages"][0].get("content") or ""):
        return None
    return _completion_response(
        content='{"supported":true,"complete":true,"relations":[{"verdict":"SUPPORT","sentence_ids":["E1.S1"]}]}'
    )


def _completion_response(
    *,
    content: str | None = None,
    tool_calls: list[dict] | None = None,
    prompt_tokens: int = 80,
    completion_tokens: int = 24,
) -> httpx.Response:
    msg: dict = {"role": "assistant", "content": content}
    finish = "stop"
    if tool_calls:
        msg["tool_calls"] = tool_calls
        finish = "tool_calls"
    return httpx.Response(
        200,
        json={
            "id": f"chatcmpl-{uuid4().hex[:12]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "deepseek-chat",
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def _stream_completion_response(
    *,
    content_parts: list[str] | None = None,
    tool_calls: list[dict] | None = None,
    prompt_tokens: int = 90,
    completion_tokens: int = 30,
) -> httpx.Response:
    cid = f"chatcmpl-{uuid4().hex[:12]}"
    created = int(time.time())
    chunks: list[dict] = []
    if tool_calls:
        for idx, tc in enumerate(tool_calls):
            chunks.append(
                {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": "deepseek-chat",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "index": idx,
                                        "id": tc["id"],
                                        "type": "function",
                                        "function": {
                                            "name": tc["function"]["name"],
                                            "arguments": tc["function"]["arguments"],
                                        },
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ],
                }
            )
        chunks.append(
            {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": "deepseek-chat",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
            }
        )
    else:
        for idx, part in enumerate(content_parts or []):
            delta = {"content": part}
            if idx == 0:
                delta["role"] = "assistant"
            chunks.append(
                {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": "deepseek-chat",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                }
            )
        chunks.append(
            {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": "deepseek-chat",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
        )
    chunks.append(
        {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": "deepseek-chat",
            "choices": [],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
    )
    payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(
        200,
        headers={"Content-Type": "text/event-stream"},
        content=payload.encode(),
    )


@pytest.fixture
async def agent_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip(
            "Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL to run Agent integration tests"
        )

    state: dict = {
        "llm_requests": [],
        "responder": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content)
        if path.endswith("/embeddings"):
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
            if review := _grounding_response(body):
                return review
            state["llm_requests"].append(body)
            responder = state["responder"]
            if responder is not None:
                return responder(body)
            return _completion_response(content="Default Vector response.")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="agent-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="agent-llm-key",
        llm_model="deepseek-chat",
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
            yield platform, client, state
    finally:
        await platform.close()


@pytest.fixture
def pg_business_table():
    dsn = os.getenv("VRAG_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Configure VRAG_TEST_POSTGRES_DSN to run Agent SQL integration tests")
    engine = create_engine(dsn, hide_parameters=True)
    table = "vector_orders_" + uuid4().hex[:10]
    qualified = f"public.{table}"
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                f"CREATE TABLE {qualified} (id INTEGER PRIMARY KEY, "
                "region VARCHAR(40) NOT NULL, revenue INTEGER NOT NULL)"
            )
            conn.exec_driver_sql(
                f"INSERT INTO {qualified} VALUES "
                "(1, 'apac', 4200), (2, 'emea', 3100), (3, 'na', 5900)"
            )
        yield dsn, "public", table
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {qualified}")
        engine.dispose()


async def test_agent_capabilities_and_fail_closed_when_llm_unconfigured(api):
    owner, _ = await _source(api)
    caps = await api.get(f"{AGENT_PREFIX}/capabilities", headers=owner)
    assert caps.status_code == 200, caps.text
    data = caps.json()
    assert data["db_schema"] == "vector_agent"
    assert data["llm_enabled"] is False
    assert data["llm_model"] is None
    assert "vector_search_knowledge" in data["tools"]
    assert "vector_query_database" in data["tools"]

    r1 = await api.post(f"{AGENT_PREFIX}/chat", headers=owner, json={"message": "hello"})
    r2 = await api.post(f"{AGENT_PREFIX}/chat/stream", headers=owner, json={"message": "hello"})
    assert r1.status_code == 503 and r1.json()["code"] == "llm_unconfigured"
    assert r2.status_code == 503 and r2.json()["code"] == "llm_unconfigured"

    # Empty listing on fresh user must succeed without missing-table errors
    sessions = await api.get(f"{AGENT_PREFIX}/sessions", headers=owner)
    memories = await api.get(f"{AGENT_PREFIX}/memories", headers=owner)
    assert sessions.status_code == 200 and sessions.json() == []
    assert memories.status_code == 200 and memories.json() == []


async def test_agent_rag_and_sql_tool_calling_with_retry_and_citations(
    agent_env, pg_business_table
):
    platform, api, state = agent_env
    dsn, schema_name, table_name = pg_business_table
    alice, source = await _source(api)

    await _upload(
        api,
        alice,
        source,
        "# Vector Queue SLA\nVector uses PostgreSQL SKIP LOCKED workers with a 15-minute SLA.",
        path="docs/runbook.md",
    )
    await _drain(platform)

    conn_resp = await api.post(
        f"{PREFIX}/db-connections",
        headers=alice,
        json={
            "name": "Revenue PG",
            "dsn": dsn,
            "tables": [{"schema_name": schema_name, "table_name": table_name}],
        },
    )
    assert conn_resp.status_code == 201, conn_resp.text
    conn_id = conn_resp.json()["id"]

    turn_step = {"count": 0}

    def scripted_llm(body: dict) -> httpx.Response:
        turn_step["count"] += 1
        step = turn_step["count"]
        if step == 1:
            return _completion_response(
                tool_calls=[
                    {
                        "id": "call_rag_1",
                        "type": "function",
                        "function": {
                            "name": "vector_search_knowledge",
                            "arguments": json.dumps(
                                {
                                    "query": "Vector Queue SLA SKIP LOCKED",
                                    "mode": "hybrid",
                                    "top_k": 3,
                                }
                            ),
                        },
                    },
                    {
                        "id": "call_list_1",
                        "type": "function",
                        "function": {"name": "vector_list_db_connections", "arguments": "{}"},
                    },
                ]
            )
        if step == 2:
            return _completion_response(
                tool_calls=[
                    {
                        "id": "call_schema_1",
                        "type": "function",
                        "function": {
                            "name": "vector_get_db_schema",
                            "arguments": json.dumps({"connection_id": conn_id}),
                        },
                    },
                    {
                        "id": "call_bad_sql",
                        "type": "function",
                        "function": {
                            "name": "vector_query_database",
                            "arguments": json.dumps(
                                {
                                    "connection_id": conn_id,
                                    "sql": f"DELETE FROM {schema_name}.{table_name}",
                                }
                            ),
                        },
                    },
                ]
            )
        if step == 3:
            # Verify the blocked SQL returned guidance in tool messages, then retry safely
            tool_msgs = [m.get("content", "") for m in body["messages"] if m.get("role") == "tool"]
            assert any("sql_blocked" in str(c) for c in tool_msgs)
            return _completion_response(
                tool_calls=[
                    {
                        "id": "call_good_sql",
                        "type": "function",
                        "function": {
                            "name": "vector_query_database",
                            "arguments": json.dumps(
                                {
                                    "connection_id": conn_id,
                                    "sql": (
                                        f"SELECT region, revenue FROM {schema_name}.{table_name} "
                                        "ORDER BY revenue DESC"
                                    ),
                                }
                            ),
                        },
                    }
                ]
            )
        if step == 4:
            return _completion_response(
                content=(
                    "Vector enforces a 15-minute SKIP LOCKED SLA [ref:E1]. "
                    "Top region is NA with revenue 5900 [sql:Q1]."
                )
            )
        # Turn 2 follow-up: ensure prior conversation history was injected by Agno
        joined = json.dumps(body["messages"])
        assert "15-minute SKIP LOCKED SLA" in joined
        return _completion_response(content="Confirmed from our prior turn: NA led at 5900.")

    state["responder"] = scripted_llm

    resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Check our queue SLA and top revenue region.",
            "mode": "auto",
            "enable_memory": False,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "succeeded"
    assert [c["ref_id"] for c in data["citations"]] == ["E1"]
    assert data["sql_citations"] == ["Q1"]
    assert data["invalid_citations"] == []
    assert len(data["sql_receipts"]) == 1
    assert data["sql_receipts"][0]["row_count"] == 3

    step_pairs = [(s["tool_name"], s["status"]) for s in data["steps"]]
    assert ("vector_search_knowledge", "succeeded") in step_pairs
    assert ("vector_list_db_connections", "succeeded") in step_pairs
    assert ("vector_get_db_schema", "succeeded") in step_pairs
    assert ("vector_query_database", "blocked") in step_pairs
    assert ("vector_query_database", "succeeded") in step_pairs

    # Verify PostgreSQL SQLAudit recorded both blocked and succeeded executions
    async with platform.sessions() as session:
        audits = (
            await session.scalars(select(SQLAudit).where(SQLAudit.user_id == alice["X-User-ID"]))
        ).all()
    assert {a.status for a in audits} == {"blocked", "succeeded"}

    # Turn 2 in the same session: verify Agno PostgreSQL session history persistence
    resp2 = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "session_id": data["session_id"],
            "message": "Remind me which region led?",
            "enable_memory": False,
        },
    )
    assert resp2.status_code == 200, resp2.text
    assert "5900" in resp2.json()["answer"]


async def test_agent_rag_first_mode_and_fabricated_citation_detection(agent_env):
    platform, api, state = agent_env
    alice, source = await _source(api)

    await _upload(
        api,
        alice,
        source,
        "# Vector Auth\nProduction requests must authenticate using signed JWT Bearer tokens.",
        path="docs/auth.md",
    )
    await _drain(platform)

    state["responder"] = lambda body: _completion_response(
        content="Use JWT Bearer tokens [ref:E1], also see fake [ref:E99] and [sql:Q99]."
    )

    resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "How does Vector authenticate production requests?",
            "mode": "rag_first",
            "strict_citations": False,
            "enable_memory": False,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["mode"] == "rag_first"
    assert len(data["evidences"]) >= 1
    assert data["steps"][0]["tool_name"] == "vector_search_knowledge"
    assert data["status"] == "partial"
    assert [c["ref_id"] for c in data["citations"]] == ["E1"]
    assert data["invalid_citations"] == ["E99", "Q99"]
    assert "invalid_citations_detected" in data["warnings"]


async def test_plain_chat_streams_provider_chunks_before_final(agent_env):
    """普通聊天逐段转发模型输出，最终事件不再重复发送整段增量。"""
    platform, _, state = agent_env
    parts = ["第一段", "，第二段", "。"]
    state["responder"] = lambda body: _stream_completion_response(content_parts=parts)
    project_id = uuid4().hex[:24]
    owner = "stream_" + uuid4().hex
    request = VectorAgentChatRequest(
        message="Hello", stream_plain_text=True, enable_memory=False, project_id=project_id
    )
    events = [event async for event in platform.agent.stream_chat(owner, request)]
    deltas = [
        json.loads(event.split("data: ", 1)[1])["text"]
        for event in events
        if event.startswith("event: delta")
    ]
    assert deltas == parts
    [saved] = await platform.agent.list_sessions(owner)
    assert saved.project_id == project_id
    assert (await platform.agent.get_session(owner, saved.session_id)).project_id == project_id
    assert not await platform.agent.list_sessions("other_" + uuid4().hex)
    assert events[-1].startswith("event: final")
    assert json.loads(events[-1].split("data: ", 1)[1])["answer"] == "".join(parts)


async def test_agent_sse_stream_chat(agent_env):
    platform, api, state = agent_env
    alice, source = await _source(api)

    await _upload(
        api,
        alice,
        source,
        "# Vector Hybrid Search\nVector merges dense cosine and BM25 sparse hits via Qdrant RRF.",
        path="docs/search.md",
    )
    await _drain(platform)

    call_idx = {"n": 0}

    def stream_responder(body: dict) -> httpx.Response:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return _stream_completion_response(
                tool_calls=[
                    {
                        "id": "call_stream_rag",
                        "type": "function",
                        "function": {
                            "name": "vector_search_knowledge",
                            "arguments": json.dumps({"query": "Qdrant RRF hybrid search"}),
                        },
                    }
                ]
            )
        return _stream_completion_response(
            content_parts=[
                "Vector fuses dense and BM25 ",
                "scores with Qdrant RRF [ref:E1].",
            ]
        )

    state["responder"] = stream_responder

    async with api.stream(
        "POST",
        f"{AGENT_PREFIX}/chat/stream",
        headers=alice,
        json={"message": "How does Vector hybrid search work?", "enable_memory": False},
    ) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        raw = (await stream.aread()).decode()

    assert "event: step" in raw
    assert "event: evidences" in raw
    assert "event: delta" in raw
    assert "event: final" in raw
    final_block = raw.split("event: final\ndata: ")[1].split("\n\n")[0]
    final = json.loads(final_block)
    assert final["status"] == "succeeded"
    assert final["answer"] == "Vector fuses dense and BM25 scores with Qdrant RRF [ref:E1]."
    assert [c["ref_id"] for c in final["citations"]] == ["E1"]
    assert final["steps"][0]["tool_name"] == "vector_search_knowledge"


async def test_agent_session_and_memory_crud_with_user_isolation(agent_env):
    _, api, state = agent_env
    alice = {"X-User-ID": "alice_" + uuid4().hex[:10]}
    bob = {"X-User-ID": "bob_" + uuid4().hex[:10]}

    state["responder"] = lambda body: _completion_response(content="Noted for Alice.")

    chat = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={"message": "Remember I prefer concise bullet points.", "enable_memory": False},
    )
    assert chat.status_code == 200, chat.text
    sid = chat.json()["session_id"]

    # Alice sees her persisted PostgreSQL session
    alice_sessions = await api.get(f"{AGENT_PREFIX}/sessions", headers=alice)
    assert alice_sessions.status_code == 200
    assert any(item["session_id"] == sid for item in alice_sessions.json())

    detail = await api.get(f"{AGENT_PREFIX}/sessions/{sid}", headers=alice)
    assert detail.status_code == 200
    detail_data = detail.json()
    assert detail_data["session_id"] == sid
    assert detail_data["run_count"] >= 1
    assert any(
        m["role"] == "assistant" and "Noted for Alice." in m["content"]
        for m in detail_data["messages"]
    )

    # Alice creates a cross-session user memory
    created_mem = await api.post(
        f"{AGENT_PREFIX}/memories",
        headers=alice,
        json={
            "memory": "Alice owns the Vector billing service.",
            "topics": ["ownership", "billing"],
        },
    )
    assert created_mem.status_code == 201, created_mem.text
    mid = created_mem.json()["memory_id"]

    alice_mems = await api.get(f"{AGENT_PREFIX}/memories", headers=alice)
    assert alice_mems.status_code == 200
    assert any(m["memory_id"] == mid for m in alice_mems.json())

    # Bob is strictly isolated from Alice's sessions and memories
    bob_sessions = await api.get(f"{AGENT_PREFIX}/sessions", headers=bob)
    bob_mems = await api.get(f"{AGENT_PREFIX}/memories", headers=bob)
    assert bob_sessions.status_code == 200 and bob_sessions.json() == []
    assert bob_mems.status_code == 200 and bob_mems.json() == []
    assert (await api.get(f"{AGENT_PREFIX}/sessions/{sid}", headers=bob)).status_code == 404
    assert (await api.delete(f"{AGENT_PREFIX}/sessions/{sid}", headers=bob)).status_code == 404
    assert (await api.delete(f"{AGENT_PREFIX}/memories/{mid}", headers=bob)).status_code == 404

    # Alice deletes her own memory and session
    assert (await api.delete(f"{AGENT_PREFIX}/memories/{mid}", headers=alice)).status_code == 200
    assert (await api.delete(f"{AGENT_PREFIX}/sessions/{sid}", headers=alice)).status_code == 200
    assert (await api.get(f"{AGENT_PREFIX}/sessions/{sid}", headers=alice)).status_code == 404


async def test_agent_os_app_factory_smoke(monkeypatch, tmp_path):
    monkeypatch.setenv("VRAG_ENVIRONMENT", "test")
    monkeypatch.setenv("VRAG_ALLOW_DEBUG_HEADER", "true")
    monkeypatch.setenv(
        "VRAG_DATABASE_URL",
        os.getenv(
            "VRAG_TEST_DATABASE_URL",
            "postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag",
        ),
    )
    monkeypatch.setenv(
        "VRAG_QDRANT_URL", os.getenv("VRAG_TEST_QDRANT_URL", "http://127.0.0.1:56333")
    )
    monkeypatch.setenv("VRAG_FERNET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("VRAG_EMBEDDING_BASE_URL", "https://embed.test.invalid/v1")
    monkeypatch.setenv("VRAG_EMBEDDING_API_KEY", "smoke-embed-key")
    monkeypatch.setenv("VRAG_LLM_BASE_URL", "https://llm.test.invalid/v1")
    monkeypatch.setenv("VRAG_LLM_API_KEY", "smoke-llm-key")
    monkeypatch.setenv("VRAG_ORIGINALS_PATH", str(tmp_path / "originals"))

    app = create_agent_os_app(default_user_id="ui-smoke-user")
    try:
        assert app.state.vector_agent_id == "vector-assistant"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://agent-os",
        ) as client:
            health = await client.get("/health")
            assert health.status_code == 200
            agents = await client.get("/agents")
            assert agents.status_code == 200
            assert any(item.get("id") == "vector-assistant" for item in agents.json())
    finally:
        await app.state.platform.close()
