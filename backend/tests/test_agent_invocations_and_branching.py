"""Integration tests for explicit @mentions (subagent/db/kb), /commands (skill/mcp), and session branching."""

import json
import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet
from test_agent import AGENT_PREFIX, _completion_response, _grounding_response
from test_ingestion import PREFIX as DATA_PREFIX
from test_ingestion import _drain, _source, _upload
from test_rag import _deterministic_vector

from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.platform import Platform


@pytest.fixture
async def inv_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    captured: dict[str, object] = {"last_messages": [], "db_list_seen": ""}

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
            captured["last_messages"] = messages
            msgs_str = json.dumps(messages, ensure_ascii=False)
            tool_msgs = [m for m in messages if m.get("role") == "tool"]

            if "SEARCH_KB_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_kb_search",
                                "type": "function",
                                "function": {
                                    "name": "vector_search_knowledge",
                                    "arguments": json.dumps({"query": "storage engine"}),
                                },
                            }
                        ]
                    )
                return _completion_response(content="Alpha uses Qdrant [ref:E1].")

            if "DB_SCOPE_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_db_list",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_db_connections",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                captured["db_list_seen"] = str(tool_msgs[-1].get("content", ""))
                return _completion_response(content="Inspected the scoped database connection.")

            user_msg = next(
                (str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"),
                "",
            )
            return _completion_response(content=f"Reply to: {user_msg}")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="inv-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="inv-llm-key",
        llm_model="deepseek-chat",
        originals_path=tmp_path / "originals",
        external_db_cidrs="127.0.0.1/32",
        mcp_servers_json=json.dumps(
            [
                {
                    "name": "docs_mcp",
                    "transport": "streamable-http",
                    "url": "http://127.0.0.1:19999/mcp",
                }
            ]
        ),
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)),
            base_url="http://test",
        ) as client:
            yield platform, client, captured
    finally:
        await platform.close()


async def test_invocations_catalog_is_owner_scoped(inv_env):
    _, api, _ = inv_env
    pg_dsn = os.getenv("VRAG_TEST_POSTGRES_DSN") or os.environ["VRAG_TEST_DATABASE_URL"]
    raw_dsn = pg_dsn.replace("postgresql+psycopg://", "postgresql://")

    alice, kb_id = await _source(api)
    bob = {"X-User-ID": "inv_bob_" + uuid4().hex[:8]}

    table_name = f"inv_tbl_{uuid4().hex[:8]}"
    with psycopg.connect(raw_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE TABLE public.{table_name} (id INT PRIMARY KEY, name TEXT)")
    try:
        db_resp = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=alice,
            json={
                "name": "Alice Sales DB",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        assert db_resp.status_code in (200, 201), db_resp.text
        db_id = db_resp.json()["id"]

        alice_inv = await api.get(f"{AGENT_PREFIX}/invocations", headers=alice)
        assert alice_inv.status_code == 200, alice_inv.text
        adata = alice_inv.json()

        assert [s["id"] for s in adata["mentions"]["subagents"]] == [
            "knowledge_researcher",
            "data_analyst",
            "report_writer",
        ]
        assert any(
            d["id"] == db_id and d["syntax"] == f"@db:{db_id}"
            for d in adata["mentions"]["databases"]
        )
        assert any(
            k["id"] == kb_id and k["syntax"] == f"@kb:{kb_id}"
            for k in adata["mentions"]["knowledge_bases"]
        )
        assert {s["id"] for s in adata["commands"]["skills"]} >= {
            "codebase-review",
            "report-writing",
            "sql-analytics",
        }
        assert any(
            m["id"] == "docs_mcp" and m["syntax"] == "/mcp:docs_mcp"
            for m in adata["commands"]["mcp_servers"]
        )

        # Cross-user isolation: Bob must NOT see Alice's DB or KB
        bob_inv = await api.get(f"{AGENT_PREFIX}/invocations", headers=bob)
        assert bob_inv.status_code == 200
        bdata = bob_inv.json()
        assert not any(d["id"] == db_id for d in bdata["mentions"]["databases"])
        assert not any(k["id"] == kb_id for k in bdata["mentions"]["knowledge_bases"])
    finally:
        with psycopg.connect(raw_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS public.{table_name}")


async def test_explicit_kb_skill_and_subagent_invocations(inv_env):
    platform, api, captured = inv_env
    alice, kb_alpha = await _source(api)
    kb_beta_resp = await api.post(
        f"{DATA_PREFIX}/sources",
        headers=alice,
        json={"name": "Beta KB", "kind": "file"},
    )
    assert kb_beta_resp.status_code == 201
    kb_beta = kb_beta_resp.json()["id"]

    await _upload(
        api,
        alice,
        kb_alpha,
        b"# Alpha Storage\nAlpha storage engine uses Qdrant vector store.\n",
        path="alpha.md",
    )
    await _upload(
        api,
        alice,
        kb_beta,
        b"# Beta Storage\nBeta storage engine uses Neo4j graph store.\n",
        path="beta.md",
    )
    await _drain(platform)

    resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": f"/codebase-review @kb:{kb_alpha} @knowledge_researcher SEARCH_KB_SCENARIO storage engine",
            "mode": "auto",
            "enable_memory": False,
            "enable_mcp": False,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "succeeded"
    assert data["invocations"]["selected_skills"] == ["codebase-review"]
    assert data["invocations"]["selected_source_ids"] == [kb_alpha]
    assert data["invocations"]["target_subagent"] == "knowledge_researcher"
    # Verify only kb_alpha chunks were retrieved
    assert data["evidences"]
    assert all(ev["source_id"] == kb_alpha for ev in data["evidences"])
    # Verify explicit skill instructions were injected into model prompt
    prompt_dump = json.dumps(captured["last_messages"], ensure_ascii=False)
    assert "[Explicitly Invoked Vector Skill: /codebase-review]" in prompt_dump

    # Unknown skill / MCP validation -> 422
    bad_skill = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={"message": "/skill:does-not-exist test", "enable_memory": False},
    )
    assert bad_skill.status_code == 422 and bad_skill.json()["code"] == "invalid_skill"

    bad_mcp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={"message": "/mcp:does-not-exist test", "enable_memory": False},
    )
    assert bad_mcp.status_code == 422 and bad_mcp.json()["code"] == "invalid_mcp_server"


async def test_explicit_db_scope_filters_connections(inv_env):
    _, api, captured = inv_env
    pg_dsn = os.getenv("VRAG_TEST_POSTGRES_DSN") or os.environ["VRAG_TEST_DATABASE_URL"]
    raw_dsn = pg_dsn.replace("postgresql+psycopg://", "postgresql://")
    alice = {"X-User-ID": "inv_db_" + uuid4().hex[:8]}
    table_name = f"inv_scope_{uuid4().hex[:8]}"

    with psycopg.connect(raw_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE TABLE public.{table_name} (id INT PRIMARY KEY)")
    try:
        r1 = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=alice,
            json={
                "name": "DB Alpha",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        r2 = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=alice,
            json={
                "name": "DB Beta",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        id1, id2 = r1.json()["id"], r2.json()["id"]

        chat = await api.post(
            f"{AGENT_PREFIX}/chat",
            headers=alice,
            json={
                "message": f"@db:{id1} DB_SCOPE_SCENARIO list connections",
                "mode": "auto",
                "enable_memory": False,
                "enable_mcp": False,
            },
        )
        assert chat.status_code == 200, chat.text
        assert chat.json()["invocations"]["selected_db_connection_ids"] == [id1]
        assert id1 in str(captured["db_list_seen"])
        assert id2 not in str(captured["db_list_seen"])
    finally:
        with psycopg.connect(raw_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS public.{table_name}")


async def test_session_branching_and_cross_user_isolation(inv_env):
    _, api, _ = inv_env
    alice = {"X-User-ID": "branch_alice_" + uuid4().hex[:8]}
    bob = {"X-User-ID": "branch_bob_" + uuid4().hex[:8]}

    # Turn 1 and Turn 2 on main session
    t1 = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={"message": "Main turn 1", "enable_memory": False, "enable_mcp": False},
    )
    assert t1.status_code == 200, t1.text
    main_sid = t1.json()["session_id"]
    turn1_run_id = t1.json()["run_id"]

    t2 = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "session_id": main_sid,
            "message": "Main turn 2",
            "enable_memory": False,
            "enable_mcp": False,
        },
    )
    assert t2.status_code == 200, t2.text

    # Fork from Turn 1 by run_id
    fork = await api.post(
        f"{AGENT_PREFIX}/sessions/{main_sid}/branch",
        headers=alice,
        json={"from_run_id": turn1_run_id, "title": "Branch From Turn 1"},
    )
    assert fork.status_code == 201, fork.text
    fdata = fork.json()
    branch_sid = fdata["session_id"]
    assert branch_sid != main_sid
    assert fdata["parent_session_id"] == main_sid
    assert fdata["branched_from_run_id"] == turn1_run_id
    assert fdata["branched_from_run_index"] == 0
    assert fdata["title"] == "Branch From Turn 1"
    assert fdata["run_count"] == 1
    assert any("Main turn 1" in m["content"] for m in fdata["messages"])
    assert not any("Main turn 2" in m["content"] for m in fdata["messages"])

    # Continue independently on the new branch
    t2b = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "session_id": branch_sid,
            "message": "Branch turn 2B",
            "enable_memory": False,
            "enable_mcp": False,
        },
    )
    assert t2b.status_code == 200, t2b.text

    # Verify branch has Turn 1 + Turn 2B, while main still has Turn 1 + Turn 2 untouched
    branch_detail = (await api.get(f"{AGENT_PREFIX}/sessions/{branch_sid}", headers=alice)).json()
    main_detail = (await api.get(f"{AGENT_PREFIX}/sessions/{main_sid}", headers=alice)).json()
    assert branch_detail["run_count"] == 2
    assert any("Branch turn 2B" in m["content"] for m in branch_detail["messages"])
    assert not any("Main turn 2" in m["content"] for m in branch_detail["messages"])
    assert main_detail["run_count"] == 2
    assert any("Main turn 2" in m["content"] for m in main_detail["messages"])
    assert not any("Branch turn 2B" in m["content"] for m in main_detail["messages"])

    # List child branches of main_sid
    branches = await api.get(f"{AGENT_PREFIX}/sessions/{main_sid}/branches", headers=alice)
    assert branches.status_code == 200
    assert [b["session_id"] for b in branches.json()] == [branch_sid]

    # Cross-user isolation: Bob cannot branch or list Alice's session
    assert (
        await api.post(
            f"{AGENT_PREFIX}/sessions/{main_sid}/branch",
            headers=bob,
            json={"from_run_index": 0},
        )
    ).status_code == 404
    assert (
        await api.get(f"{AGENT_PREFIX}/sessions/{main_sid}/branches", headers=bob)
    ).status_code == 404
