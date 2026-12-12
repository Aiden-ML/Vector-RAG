"""Targeted regression tests for system QA findings QA-01 through QA-11 + MCP permissions."""

import asyncio
import json
import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from agno.tools.function import Function
from agno.tools.toolkit import Toolkit
from cryptography.fernet import Fernet
from test_agent import AGENT_PREFIX, _completion_response
from test_agent_permissions_and_guardrails import _sse_stream_response
from test_ingestion import PREFIX as DATA_PREFIX
from test_ingestion import _drain
from test_rag import _deterministic_vector

from vector_rag.agent.invocations import parse_inline_invocations
from vector_rag.agent.permissions import apply_permission_policy
from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.platform import Platform


def test_qa07_inline_command_stripping_preserves_markdown_newlines_and_indent():
    raw = "/report-writing\n# Title\n- item 1\n  - nested item\n\n```python\n    x = 1\n```"
    parsed = parse_inline_invocations(raw, known_skills={"report-writing"}, known_mcp_servers=set())
    assert parsed.selected_skills == ["report-writing"]
    assert (
        "# Title\n- item 1\n  - nested item\n\n```python\n    x = 1\n```" == parsed.cleaned_message
    )


def test_mcp_toolkit_functions_inherit_permission_mode():
    async def dummy_mcp_tool(arg: str) -> str:
        return arg

    tk = Toolkit(name="demo_mcp")
    fn = Function.from_callable(dummy_mcp_tool)
    tk.functions[fn.name] = fn

    apply_permission_policy([tk], "ask_every")
    assert fn.requires_confirmation is True
    assert fn.approval_type == "required"

    apply_permission_policy([tk], "default")
    assert fn.requires_confirmation is True

    apply_permission_policy([tk], "full_auto")
    assert fn.requires_confirmation is False
    assert fn.approval_type == "audit"


@pytest.fixture
async def qa5_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    captured: dict[str, object] = {"prompts": [], "db_list_after_resume": ""}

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
            messages = body["messages"]
            is_stream = bool(body.get("stream"))
            msgs_str = json.dumps(messages, ensure_ascii=False)
            captured["prompts"].append(msgs_str)  # type: ignore[union-attr]
            tool_msgs = [m for m in messages if m.get("role") == "tool"]
            tool_names_called = [
                tc.get("function", {}).get("name")
                for m in messages
                if m.get("role") == "assistant"
                for tc in (m.get("tool_calls") or [])
            ]

            def reply(*, content: str | None = None, tool_calls: list[dict] | None = None):
                if is_stream:
                    return _sse_stream_response(content=content, tool_calls=tool_calls)
                return _completion_response(content=content, tool_calls=tool_calls)

            # QA-03: Plan phase calls workspace list tool
            if "READ-ONLY PLAN MODE" in msgs_str and "PLAN_PAUSE_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_plan_ws",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_workspace_files",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                return reply(content="1. Inspect workspace\n2. Write summary")

            # QA-02: Plan execution calls write tool
            if "Execute this approved plan" in msgs_str and "PLAN_EXEC_PAUSE" in msgs_str:
                if not tool_msgs:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_plan_exec_write",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "plans/out.md", "content": "plan exec result"}
                                    ),
                                },
                            }
                        ]
                    )
                return reply(content="Executed plan.")

            if "READ-ONLY PLAN MODE" in msgs_str:
                return reply(content="1. Step one\n2. Step two")

            # QA-02: Goal mode calls write tool
            if "GOAL MODE" in msgs_str and "GOAL_PAUSE_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_goal_write",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "goal/out.md", "content": "goal result"}
                                    ),
                                },
                            }
                        ]
                    )
                return reply(content="Goal achieved.\n[GOAL_COMPLETE]")

            if "GOAL MODE" in msgs_str:
                return reply(content="Goal skill verified.\n[GOAL_COMPLETE]")

            # QA-08 + QA-09 + QA-10: two sequential approvals (write file 1 -> write file 2 + list dbs)
            if "MULTI_ROUND_SCENARIO" in msgs_str:
                write_count = sum(
                    1 for n in tool_names_called if n == "vector_write_workspace_file"
                )
                if write_count == 0:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_w1",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "multi/first.md", "content": "first file"}
                                    ),
                                },
                            }
                        ]
                    )
                if "vector_list_db_connections" not in tool_names_called:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_db_after_resume",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_db_connections",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                if write_count == 1:
                    captured["db_list_after_resume"] = str(tool_msgs[-1].get("content", ""))
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_w2",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "multi/second.md", "content": "second file"}
                                    ),
                                },
                            }
                        ]
                    )
                return reply(content="Wrote both files and checked scoped DB.")

            # QA-04 & QA-11: single tool call that pauses under ask_every
            if "SSE_PAUSE_SCENARIO" in msgs_str or "BG_TASK_PAUSE" in msgs_str:
                if not tool_msgs:
                    return reply(
                        tool_calls=[
                            {
                                "id": "tc_ws_single",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_workspace_files",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                last_tool = str(tool_msgs[-1].get("content", ""))
                if "Rejected by user" in last_tool or "not confirmed" in last_tool.lower():
                    return reply(content="Skipped workspace list after rejection.")
                return reply(content="Completed after approval.")

            user_msg = next(
                (str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"),
                "",
            )
            return reply(content=f"Echo: {user_msg}")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="qa5-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="qa5-llm-key",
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
            yield platform, client, captured
    finally:
        await platform.close()


async def test_qa01_parallel_writes_to_same_session_preserve_both_runs(qa5_env):
    _, api, _ = qa5_env
    user = {"X-User-ID": "qa01_" + uuid4().hex[:8]}
    sid = "sess_" + uuid4().hex[:12]

    r1, r2 = await asyncio.gather(
        api.post(
            f"{AGENT_PREFIX}/chat",
            headers=user,
            json={"session_id": sid, "message": "Parallel message A", "enable_memory": False},
        ),
        api.post(
            f"{AGENT_PREFIX}/chat",
            headers=user,
            json={"session_id": sid, "message": "Parallel message B", "enable_memory": False},
        ),
    )
    assert r1.status_code == 200 and r2.status_code == 200
    detail = (await api.get(f"{AGENT_PREFIX}/sessions/{sid}", headers=user)).json()
    assert detail["run_count"] == 2
    all_text = " ".join(m["content"] for m in detail["messages"])
    assert "Parallel message A" in all_text and "Parallel message B" in all_text


async def test_qa02_qa03_plan_and_goal_pause_http_and_sse(qa5_env):
    _, api, _ = qa5_env
    user = {"X-User-ID": "qa02_" + uuid4().hex[:8]}

    # QA-03: Plan phase pauses under ask_every
    p_plan = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "PLAN_PAUSE_SCENARIO",
            "mode": "plan",
            "execute_plan": False,
            "permission_mode": "ask_every",
            "enable_memory": False,
        },
    )
    assert p_plan.status_code == 200, p_plan.text
    pd = p_plan.json()
    assert pd["status"] == "awaiting_approval"
    assert pd["permission_mode"] == "ask_every"
    assert pd["pending_approvals"][0]["tool_name"] == "vector_list_workspace_files"

    # QA-02: Plan execution pauses under auto & SSE emits approval_required
    async with api.stream(
        "POST",
        f"{AGENT_PREFIX}/chat/stream",
        headers=user,
        json={
            "message": "PLAN_EXEC_PAUSE",
            "mode": "plan",
            "execute_plan": True,
            "permission_mode": "auto",
            "enable_memory": False,
        },
    ) as resp:
        assert resp.status_code == 200
        raw = (await resp.aread()).decode("utf-8")
    assert "event: approval_required" in raw
    assert '"status": "awaiting_approval"' in raw
    assert '"permission_mode": "auto"' in raw

    # QA-02: Goal mode pauses under auto
    g_resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "GOAL_PAUSE_SCENARIO",
            "mode": "goal",
            "permission_mode": "auto",
            "enable_memory": False,
        },
    )
    assert g_resp.status_code == 200, g_resp.text
    gd = g_resp.json()
    assert gd["status"] == "awaiting_approval"
    assert gd["permission_mode"] == "auto"
    assert gd["pending_approvals"][0]["tool_name"] == "vector_write_workspace_file"


async def test_qa04_sse_paused_run_continues_cleanly_on_approve_and_reject(qa5_env):
    _, api, _ = qa5_env
    user = {"X-User-ID": "qa04_" + uuid4().hex[:8]}

    async def _run_sse_and_extract_approval():
        async with api.stream(
            "POST",
            f"{AGENT_PREFIX}/chat/stream",
            headers=user,
            json={
                "message": "/report-writing SSE_PAUSE_SCENARIO",
                "mode": "auto",
                "permission_mode": "ask_every",
                "enable_memory": False,
            },
        ) as resp:
            assert resp.status_code == 200
            body = (await resp.aread()).decode("utf-8")
        approval_payload = None
        for block in body.split("\n\n"):
            if "event: approval_required" in block:
                for line in block.splitlines():
                    if line.startswith("data:"):
                        approval_payload = json.loads(line.split(":", 1)[1].strip())
        assert approval_payload is not None, body
        assert approval_payload["invocations"]["selected_skills"] == ["report-writing"]
        return approval_payload

    # 1) SSE pause -> approve via /continue
    ap1 = await _run_sse_and_extract_approval()
    c1 = await api.post(
        f"{AGENT_PREFIX}/runs/{ap1['run_id']}/continue",
        headers=user,
        json={
            "session_id": ap1["session_id"],
            "permission_mode": "ask_every",
            "decisions": [
                {"tool_call_id": ap1["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert c1.status_code == 200, c1.text
    assert c1.json()["status"] == "succeeded"
    assert c1.json()["invocations"]["selected_skills"] == ["report-writing"]

    # 2) SSE pause -> reject via /continue
    ap2 = await _run_sse_and_extract_approval()
    c2 = await api.post(
        f"{AGENT_PREFIX}/runs/{ap2['run_id']}/continue",
        headers=user,
        json={
            "session_id": ap2["session_id"],
            "permission_mode": "ask_every",
            "decisions": [
                {
                    "tool_call_id": ap2["pending_approvals"][0]["tool_call_id"],
                    "approved": False,
                    "note": "Rejected by user",
                }
            ],
        },
    )
    assert c2.status_code == 200, c2.text
    assert c2.json()["status"] == "succeeded"
    assert "skipped" in c2.json()["answer"].lower()


async def test_qa05_list_branches_returns_more_than_200_children_and_paginates(qa5_env):
    _, api, _ = qa5_env
    user = {"X-User-ID": "qa05_" + uuid4().hex[:8]}

    base = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={"message": "Root session for 205 branches", "enable_memory": False},
    )
    assert base.status_code == 200
    parent_sid = base.json()["session_id"]

    # Create 205 child branches concurrently in batches
    for batch_start in range(0, 205, 25):
        batch_end = min(205, batch_start + 25)
        resps = await asyncio.gather(
            *[
                api.post(
                    f"{AGENT_PREFIX}/sessions/{parent_sid}/branch",
                    headers=user,
                    json={"from_run_index": 0, "title": f"Branch {i}"},
                )
                for i in range(batch_start, batch_end)
            ]
        )
        assert all(r.status_code == 201 for r in resps)

    all_branches = await api.get(
        f"{AGENT_PREFIX}/sessions/{parent_sid}/branches",
        headers=user,
        params={"limit": 500, "offset": 0},
    )
    assert all_branches.status_code == 200
    assert len(all_branches.json()) == 205

    page2 = await api.get(
        f"{AGENT_PREFIX}/sessions/{parent_sid}/branches",
        headers=user,
        params={"limit": 100, "offset": 200},
    )
    assert page2.status_code == 200
    assert len(page2.json()) == 5


async def test_qa06_plan_and_goal_inject_explicit_skill_and_cleaned_message(qa5_env):
    _, api, captured = qa5_env
    user = {"X-User-ID": "qa06_" + uuid4().hex[:8]}

    captured["prompts"] = []
    p = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "/report-writing Draft architecture brief",
            "mode": "plan",
            "execute_plan": False,
            "enable_memory": False,
        },
    )
    assert p.status_code == 200 and p.json()["invocations"]["selected_skills"] == ["report-writing"]
    plan_prompt = str(captured["prompts"][-1])  # type: ignore[index]
    assert "[Explicitly Invoked Vector Skill: /report-writing]" in plan_prompt
    assert "/report-writing Draft" not in plan_prompt

    captured["prompts"] = []
    g = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "/report-writing Complete goal brief",
            "mode": "goal",
            "enable_memory": False,
        },
    )
    assert g.status_code == 200 and g.json()["invocations"]["selected_skills"] == ["report-writing"]
    goal_prompt = str(captured["prompts"][-1])  # type: ignore[index]
    assert "[Explicitly Invoked Vector Skill: /report-writing]" in goal_prompt
    assert "/report-writing Complete" not in goal_prompt


async def test_qa08_qa09_qa10_multi_round_approval_preserves_artifacts_invocations_and_db_scope(
    qa5_env,
):
    _, api, captured = qa5_env
    pg_dsn = os.getenv("VRAG_TEST_POSTGRES_DSN") or os.environ["VRAG_TEST_DATABASE_URL"]
    raw_dsn = pg_dsn.replace("postgresql+psycopg://", "postgresql://")
    user = {"X-User-ID": "qa08_" + uuid4().hex[:8]}
    table_name = f"qa08_tbl_{uuid4().hex[:8]}"

    with psycopg.connect(raw_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE TABLE public.{table_name} (id INT PRIMARY KEY)")
    try:
        r1 = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=user,
            json={
                "name": "Scoped DB 1",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        r2 = await api.post(
            f"{DATA_PREFIX}/db-connections",
            headers=user,
            json={
                "name": "Unselected DB 2",
                "dsn": raw_dsn,
                "tables": [{"schema_name": "public", "table_name": table_name}],
            },
        )
        id1, id2 = r1.json()["id"], r2.json()["id"]

        # Round 1: pauses on multi/first.md
        p1 = await api.post(
            f"{AGENT_PREFIX}/chat",
            headers=user,
            json={
                "message": f"@db:{id1} /report-writing MULTI_ROUND_SCENARIO",
                "mode": "auto",
                "permission_mode": "auto",
                "enable_memory": False,
            },
        )
        assert p1.status_code == 200, p1.text
        d1 = p1.json()
        assert d1["status"] == "awaiting_approval"
        assert d1["invocations"]["selected_db_connection_ids"] == [id1]
        assert d1["invocations"]["selected_skills"] == ["report-writing"]

        # Continue Round 1 -> writes first.md, runs scoped vector_list_db_connections, pauses on second.md
        p2 = await api.post(
            f"{AGENT_PREFIX}/runs/{d1['run_id']}/continue",
            headers=user,
            json={
                "session_id": d1["session_id"],
                "permission_mode": "auto",
                "decisions": [
                    {"tool_call_id": d1["pending_approvals"][0]["tool_call_id"], "approved": True}
                ],
            },
        )
        assert p2.status_code == 200, p2.text
        d2 = p2.json()
        assert d2["status"] == "awaiting_approval"
        assert "multi/first.md" in d2["artifacts_written"]
        assert d2["invocations"]["selected_db_connection_ids"] == [id1]
        # QA-10: after resume, vector_list_db_connections MUST ONLY return id1, NOT id2
        assert id1 in str(captured["db_list_after_resume"])
        assert id2 not in str(captured["db_list_after_resume"])

        # Continue Round 2 -> writes second.md and completes
        p3 = await api.post(
            f"{AGENT_PREFIX}/runs/{d2['run_id']}/continue",
            headers=user,
            json={
                "session_id": d2["session_id"],
                "permission_mode": "auto",
                "decisions": [
                    {"tool_call_id": d2["pending_approvals"][0]["tool_call_id"], "approved": True}
                ],
            },
        )
        assert p3.status_code == 200, p3.text
        d3 = p3.json()
        assert d3["status"] == "succeeded"
        # QA-08: final artifacts_written MUST contain BOTH files
        assert set(d3["artifacts_written"]) == {"multi/first.md", "multi/second.md"}
        # QA-09: final invocations MUST retain original scope
        assert d3["invocations"]["selected_db_connection_ids"] == [id1]
        assert d3["invocations"]["selected_skills"] == ["report-writing"]
    finally:
        with psycopg.connect(raw_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS public.{table_name}")


async def test_qa11_background_task_tracks_awaiting_approval_and_updates_after_continue(qa5_env):
    platform, api, _ = qa5_env
    user = {"X-User-ID": "qa11_" + uuid4().hex[:8]}

    created = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=user,
        json={
            "message": "BG_TASK_PAUSE",
            "mode": "auto",
            "permission_mode": "ask_every",
            "enable_memory": False,
        },
    )
    assert created.status_code == 202, created.text
    task_id = created.json()["task_id"]
    await _drain(platform)

    # While awaiting approval, task detail status MUST be awaiting_approval
    paused_task = (await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=user)).json()
    assert paused_task["status"] == "awaiting_approval"
    res = paused_task["result"]
    assert res["status"] == "awaiting_approval"
    assert len(res["pending_approvals"]) == 1

    # Approve via /continue -> background task detail MUST sync to succeeded with final answer
    cont = await api.post(
        f"{AGENT_PREFIX}/runs/{res['run_id']}/continue",
        headers=user,
        json={
            "session_id": res["session_id"],
            "permission_mode": "ask_every",
            "decisions": [
                {"tool_call_id": res["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert cont.status_code == 200, cont.text

    final_task = (await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=user)).json()
    assert final_task["status"] == "succeeded"
    assert final_task["result"]["status"] == "succeeded"
    assert final_task["result"]["pending_approvals"] == []
    assert "Completed after approval" in final_task["result"]["answer"]
