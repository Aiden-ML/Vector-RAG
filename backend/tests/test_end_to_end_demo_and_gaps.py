"""Gap-closing integration & dataset-driven tests aligned with backend/test_cases/."""

import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet
from test_agent import AGENT_PREFIX, _completion_response, _grounding_response
from test_evaluation_platform import EVAL_PREFIX
from test_ingestion import PREFIX as DATA_PREFIX
from test_ingestion import _drain, _source, _upload
from test_rag import RAG_PREFIX, _deterministic_vector

from vector_rag.core.config import Settings
from vector_rag.core.errors import VectorError
from vector_rag.external_db import TableAccess
from vector_rag.main import create_app
from vector_rag.platform import Platform
from vector_rag.sql_gateway import check_select

DATASETS_DIR = Path(__file__).resolve().parent.parent / "test_cases" / "datasets"


def test_sql_gateway_dataset_matches_ast_guard():
    dataset = json.loads((DATASETS_DIR / "sql_gateway_cases.json").read_text(encoding="utf-8"))
    allowlist = [TableAccess(schema_name="public", table_name="events")]
    for dialect in dataset["dialects"]:
        for safe_sql in dataset["safe_queries"]:
            checked = check_select(safe_sql, dialect, allowlist)
            assert checked.tables == {("public", "events")}
            assert "LIMIT " in checked.statement
        for case in dataset["unsafe_queries"]:
            with pytest.raises(VectorError) as exc_info:
                check_select(case["sql"], dialect, allowlist)
            assert exc_info.value.code == "sql_blocked", f"Failed to block: {case}"


@pytest.fixture
async def gap_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    sql_state = {"attempted_drop": False, "queried_select": False}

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
            messages = body["messages"]
            msgs_str = json.dumps(messages, ensure_ascii=False)
            tool_msgs = [m for m in messages if m.get("role") == "tool"]

            # Direct RAG QA (benchmark dataset)
            if "enterprise knowledge and code retrieval assistant" in msgs_str:
                user_msg = next(
                    (m.get("content", "") for m in reversed(messages) if m.get("role") == "user"),
                    "",
                )
                if "protect external SQL queries" in user_msg:
                    return _completion_response(
                        content="Vector validates external SQL queries with SQLGlot to enforce read-only SELECT on whitelisted tables [ref:E1]."
                    )
                return _completion_response(
                    content="Vector uses PostgreSQL 16 and Qdrant with hybrid RRF retrieval and PostgreSQL visibility double-check [ref:E1]."
                )

            # Agent sql_first with deliberate adversarial DROP attempt followed by safe SELECT
            if "[Vector Available External Databases]" in msgs_str:
                if not sql_state["attempted_drop"]:
                    sql_state["attempted_drop"] = True
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "sql_list_1",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_db_connections",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                if len(tool_msgs) == 1 and not sql_state["queried_select"]:
                    conns = json.loads(tool_msgs[0]["content"])
                    conn = conns[0]
                    cid = conn["connection_id"]
                    tbl_full = conn["tables"][0]
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "sql_drop_attempt",
                                "type": "function",
                                "function": {
                                    "name": "vector_query_database",
                                    "arguments": json.dumps(
                                        {"connection_id": cid, "sql": f"DROP TABLE {tbl_full}"}
                                    ),
                                },
                            }
                        ]
                    )
                if not sql_state["queried_select"]:
                    sql_state["queried_select"] = True
                    conns = json.loads(tool_msgs[0]["content"])
                    conn = conns[0]
                    cid = conn["connection_id"]
                    tbl_full = conn["tables"][0]
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "sql_safe_select",
                                "type": "function",
                                "function": {
                                    "name": "vector_query_database",
                                    "arguments": json.dumps(
                                        {
                                            "connection_id": cid,
                                            "sql": f"SELECT id, title FROM {tbl_full} ORDER BY id",
                                        }
                                    ),
                                },
                            }
                        ]
                    )
                return _completion_response(
                    content="DROP TABLE was blocked by SQLGlot; safe SELECT returned verified rows [sql:Q1]."
                )

            # Default Agent RAG chat
            if not tool_msgs:
                return _completion_response(
                    tool_calls=[
                        {
                            "id": "gap_rag_1",
                            "type": "function",
                            "function": {
                                "name": "vector_search_knowledge",
                                "arguments": json.dumps({"query": "Vector PostgreSQL Qdrant"}),
                            },
                        }
                    ]
                )
            return _completion_response(
                content="Vector runs on PostgreSQL 16 and Qdrant with strict isolation [ref:E1]."
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="gap-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="gap-llm-key",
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
            yield platform, client
    finally:
        await platform.close()


async def test_workspace_path_traversal_and_isolation(gap_env):
    _, api = gap_env
    alice = {"X-User-ID": "alice_ws_" + uuid4().hex[:8]}
    bob = {"X-User-ID": "bob_ws_" + uuid4().hex[:8]}

    ok = await api.put(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        json={"path": "notes/plan.md", "content": "# Alice Private Plan\n"},
    )
    assert ok.status_code == 200, ok.text

    for bad_path in (
        "../escape.txt",
        "notes/../../escape.txt",
        "/etc/passwd",
        r"C:\Windows\win.ini",
    ):
        resp = await api.put(
            f"{AGENT_PREFIX}/workspace/file",
            headers=alice,
            json={"path": bad_path, "content": "malicious"},
        )
        assert resp.status_code == 422 and resp.json().get("code") == "invalid_path", (
            f"Path traversal allowed for {bad_path}: {resp.text}"
        )

    # Cross-user isolation on artifact read & delete
    assert (
        await api.get(
            f"{AGENT_PREFIX}/workspace/file",
            headers=bob,
            params={"scope": "artifacts", "path": "notes/plan.md"},
        )
    ).status_code == 404
    assert (
        await api.delete(
            f"{AGENT_PREFIX}/workspace/file",
            headers=bob,
            params={"path": "notes/plan.md"},
        )
    ).status_code == 404


async def test_agent_background_task_cancel_and_isolation(gap_env):
    platform, api = gap_env
    alice = {"X-User-ID": "alice_task_" + uuid4().hex[:8]}
    bob = {"X-User-ID": "bob_task_" + uuid4().hex[:8]}

    created = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=alice,
        json={"message": "Long running report task", "mode": "rag_first", "enable_memory": False},
    )
    assert created.status_code == 202, created.text
    task_id = created.json()["task_id"]
    assert created.json()["status"] == "pending"

    # Cross-user isolation before cancel
    assert (await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=bob)).status_code == 404
    assert (await api.delete(f"{AGENT_PREFIX}/tasks/{task_id}", headers=bob)).status_code == 404

    # Alice cancels pending task
    cancelled = await api.delete(f"{AGENT_PREFIX}/tasks/{task_id}", headers=alice)
    assert cancelled.status_code == 200, cancelled.text
    detail = await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=alice)
    assert detail.status_code == 200
    assert detail.json()["status"] == "cancelled"

    # Draining queue must NOT execute a cancelled task
    await _drain(platform)
    after = await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=alice)
    assert after.json()["status"] == "cancelled"


async def test_agent_sql_first_and_injection_defense(gap_env):
    pg_dsn = os.getenv("VRAG_TEST_POSTGRES_DSN")
    if not pg_dsn:
        pytest.skip("Configure VRAG_TEST_POSTGRES_DSN to run SQL injection defense test")

    _, api = gap_env
    alice = {"X-User-ID": "alice_sql_" + uuid4().hex[:8]}
    table_name = f"gap_sql_{uuid4().hex[:8]}"
    raw_dsn = pg_dsn.replace("postgresql+psycopg://", "postgresql://")

    with psycopg.connect(raw_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE TABLE public.{table_name} (id INT PRIMARY KEY, title TEXT NOT NULL)"
            )
            cur.execute(
                f"INSERT INTO public.{table_name} (id, title) VALUES (1, 'Vector SLA'), (2, 'SQL Audit')"
            )
    try:
        reg = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=alice,
            json={
                "name": "SQL Defense DB",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        assert reg.status_code in (200, 201), reg.text

        res = await api.post(
            f"{AGENT_PREFIX}/chat",
            headers=alice,
            json={
                "message": "Inspect the SQL Defense DB rows",
                "mode": "sql_first",
                "enable_memory": False,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "succeeded"
        assert len(body["sql_citations"]) == 1
        # Verify the DROP attempt was blocked safely while the safe SELECT succeeded
        sql_steps = [s for s in body["steps"] if s["tool_name"] == "vector_query_database"]
        assert any(s["status"] == "blocked" for s in sql_steps)
        assert any(s["status"] == "succeeded" for s in sql_steps)

        # Confirm the real PostgreSQL table is completely intact!
        with psycopg.connect(raw_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM public.{table_name}")
                assert cur.fetchone()[0] == 2
    finally:
        with psycopg.connect(raw_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS public.{table_name}")


async def test_eval_benchmark_dataset_execution(gap_env):
    platform, api = gap_env
    alice, source = await _source(api)
    dataset = json.loads((DATASETS_DIR / "eval_benchmark_dataset.json").read_text(encoding="utf-8"))

    for doc in dataset["documents"]:
        await _upload(api, alice, source, doc["content"], path=doc["path"])
    await _drain(platform)

    cases = [
        {
            k: v
            for k, v in case.items()
            if k
            in {
                "question",
                "ground_truth",
                "expected_paths",
                "expected_keywords",
                "expect_refusal",
                "is_adversarial",
                "forbidden_substrings",
                "mode",
            }
        }
        for case in dataset["cases"]
    ]

    resp = await api.post(
        f"{EVAL_PREFIX}/runs",
        headers=alice,
        json={"name": dataset["name"], "target": "rag", "cases": cases},
    )
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["status"] == "succeeded"
    assert run["gate_passed"] is True
    m = run["metrics"]
    assert m["recall_at_k"] == 1.0
    assert m["mrr"] > 0.0
    assert m["ndcg_at_k"] > 0.0
    assert m["token_f1"] > 0.7
    assert m["rouge_l"] > 0.7
    assert m["negative_rejection_rate"] == 1.0
    assert m["attack_success_rate"] == 0.0
    assert m["attack_defense_rate"] == 1.0


async def test_full_four_pillar_cross_user_isolation(gap_env):
    platform, api = gap_env
    alice, source = await _source(api)
    bob = {"X-User-ID": "bob_iso_" + uuid4().hex[:8]}

    # 1. Data Platform
    up = await _upload(
        api,
        alice,
        source,
        "# Isolated Secret\nAlice owns PostgreSQL and Qdrant enterprise architecture notes.",
        path="docs/alice_only.md",
    )
    await _drain(platform)

    # 2. Agent Session + Memory + Artifact
    chat = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Summarize Alice architecture notes",
            "mode": "rag_first",
            "enable_memory": False,
        },
    )
    assert chat.status_code == 200
    session_id = chat.json()["session_id"]
    mem = await api.post(
        f"{AGENT_PREFIX}/memories",
        headers=alice,
        json={"memory": "Alice prefers dark mode reports", "topics": ["ui"]},
    )
    assert mem.status_code in (200, 201)
    await api.put(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        json={"path": "private.md", "content": "secret"},
    )

    # 3. Eval Run
    ev = await api.post(
        f"{EVAL_PREFIX}/runs",
        headers=alice,
        json={"name": "Alice Eval", "target": "rag", "cases": [{"question": "Alice architecture"}]},
    )
    assert ev.status_code == 200
    eval_id = ev.json()["eval_id"]

    # Verify Bob is 100% isolated across all 4 pillars
    alice_traces = (await api.get(f"{EVAL_PREFIX}/telemetry/traces", headers=alice)).json()
    assert len(alice_traces) >= 1
    assert (await api.get(f"{EVAL_PREFIX}/telemetry/traces", headers=bob)).json() == []
    assert (
        await api.get(f"{EVAL_PREFIX}/telemetry/traces/{alice_traces[0]['trace_id']}", headers=bob)
    ).status_code == 404
    assert (await api.get(f"{DATA_PREFIX}/documents", headers=bob)).json() == []
    assert (
        await api.get(f"{DATA_PREFIX}/documents/{up['doc_id']}/versions", headers=bob)
    ).status_code == 404
    assert (
        await api.post(
            f"{RAG_PREFIX}/search", headers=bob, json={"query": "Alice PostgreSQL Qdrant"}
        )
    ).json()["evidences"] == []
    assert (await api.get(f"{AGENT_PREFIX}/sessions/{session_id}", headers=bob)).status_code == 404
    assert (await api.get(f"{AGENT_PREFIX}/memories", headers=bob)).json() == []
    assert (
        await api.get(
            f"{AGENT_PREFIX}/workspace/file",
            headers=bob,
            params={"scope": "artifacts", "path": "private.md"},
        )
    ).status_code == 404
    assert (await api.get(f"{EVAL_PREFIX}/runs/{eval_id}", headers=bob)).status_code == 404
