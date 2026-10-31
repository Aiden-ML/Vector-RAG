"""Integration tests for Vector Agent Pro: Skills, Workspace, Web, Subagents, Plan/Goal, Queues, MCP."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest
from test_agent import AGENT_PREFIX, _completion_response
from test_ingestion import _drain, _source, _upload

from vector_rag.agent.mcp_bridge import parse_mcp_servers
from vector_rag.agent.mcp_server import create_vector_mcp_server
from vector_rag.agent.os_app import create_agent_os_app
from vector_rag.agent.web import fetch_webpage, validate_web_url
from vector_rag.core.errors import VectorError

pytest_plugins = ["test_agent"]


async def test_skills_and_extended_capabilities(agent_env):
    _, api, _ = agent_env
    alice = {"X-User-ID": "skills_" + uuid4().hex[:8]}

    caps = await api.get(f"{AGENT_PREFIX}/capabilities", headers=alice)
    assert caps.status_code == 200, caps.text
    data = caps.json()
    assert set(data["modes"]) == {"auto", "rag_first", "sql_first", "plan", "goal"}
    assert data["async_memory_queue"] is True
    assert data["task_queue"] is True
    assert data["workspace_enabled"] is True
    assert set(data["subagents"]) == {"knowledge_researcher", "data_analyst", "report_writer"}
    skill_names = {s["name"] for s in data["skills"]}
    assert {"sql-analytics", "codebase-review", "report-writing"}.issubset(skill_names)

    skills_resp = await api.get(f"{AGENT_PREFIX}/skills", headers=alice)
    assert skills_resp.status_code == 200
    assert {s["name"] for s in skills_resp.json()} == skill_names


async def test_workspace_tree_preview_write_and_isolation(agent_env):
    platform, api, _ = agent_env
    alice, source = await _source(api)
    bob = {"X-User-ID": "bob_ws_" + uuid4().hex[:8]}

    await _upload(
        api,
        alice,
        source,
        "# Arch\nLine 2 Vector\nLine 3 PG+Qdrant\n",
        path="docs/architecture.md",
    )
    await _drain(platform)

    # Write a sandbox artifact as Alice
    w = await api.put(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        json={"path": "reports/summary.md", "content": "# Summary\nAll green.\n"},
    )
    assert w.status_code == 200, w.text
    assert w.json()["path"] == "reports/summary.md"

    # Folder tree includes both knowledge and artifacts roots
    tree = await api.get(f"{AGENT_PREFIX}/workspace/tree", headers=alice)
    assert tree.status_code == 200
    tree_data = tree.json()
    assert tree_data["total_files"] >= 2
    roots = {r["name"]: r for r in tree_data["roots"]}
    assert roots["knowledge"]["children"][0]["name"] == "docs"
    assert roots["artifacts"]["children"][0]["name"] == "reports"

    # Bounded file previews work for both scopes
    k_file = await api.get(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        params={
            "scope": "knowledge",
            "path": "docs/architecture.md",
            "start_line": 2,
            "end_line": 3,
        },
    )
    assert k_file.status_code == 200
    assert "Line 2 Vector" in k_file.json()["content"]

    a_file = await api.get(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        params={"scope": "artifacts", "path": "reports/summary.md"},
    )
    assert a_file.status_code == 200
    assert "All green." in a_file.json()["content"]

    # Path traversal blocked strictly
    bad = await api.put(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        json={"path": "../escape.txt", "content": "hack"},
    )
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_path"

    # Cross-user isolation: Bob sees zero files and gets 404
    bob_tree = await api.get(f"{AGENT_PREFIX}/workspace/tree", headers=bob)
    assert bob_tree.status_code == 200 and bob_tree.json()["total_files"] == 0
    assert (
        await api.get(
            f"{AGENT_PREFIX}/workspace/file",
            headers=bob,
            params={"scope": "artifacts", "path": "reports/summary.md"},
        )
    ).status_code == 404

    # Alice deletes artifact
    d = await api.delete(
        f"{AGENT_PREFIX}/workspace/file",
        headers=alice,
        params={"path": "reports/summary.md"},
    )
    assert d.status_code == 200 and d.json()["status"] == "deleted"


async def test_web_fetch_ssrf_guard_and_html_extraction(agent_env):
    platform, _, _ = agent_env

    # Loopback and cloud metadata IPs must be rejected when not allowlisted
    for blocked_url in (
        "http://127.0.0.1:55432/",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "http://user:pass@example.com/",
    ):
        with pytest.raises(VectorError) as exc:
            validate_web_url(blocked_url, platform.settings)
        assert exc.value.code in {"web_host_denied", "invalid_url"}

    # Serve a real local HTML page and explicitly allow 127.0.0.1/32 for this test
    class PageHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            html = (
                b"<html><head><title>Vector Docs</title><script>evil()</script></head>"
                b"<body><h1>Overview</h1><p>Hybrid RRF retrieval.</p>"
                b"<a href='/guide'>Read Guide</a></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

    server = ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        platform.settings.web_allowed_cidrs = "127.0.0.1/32"
        # Use a real AsyncClient (bypassing mock transport for local HTTP server)
        old_http = platform.http
        platform.http = httpx.AsyncClient()
        try:
            page = await fetch_webpage(platform, f"http://127.0.0.1:{port}/index.html")
        finally:
            await platform.http.aclose()
            platform.http = old_http
        assert page["title"] == "Vector Docs"
        assert "Hybrid RRF retrieval." in page["content"]
        assert "evil()" not in page["content"]
        assert page["links"][0]["url"] == f"http://127.0.0.1:{port}/guide"
    finally:
        server.shutdown()


async def test_subagent_delegation_shares_ledger_and_citations(agent_env):
    platform, api, state = agent_env
    alice, source = await _source(api)
    await _upload(
        api,
        alice,
        source,
        "# Vector Queue\nVector processes memory distillation via SKIP LOCKED workers.",
        path="docs/queue.md",
    )
    await _drain(platform)

    calls = {"n": 0}

    def responder(body: dict) -> httpx.Response:
        calls["n"] += 1
        msgs = json.dumps(body["messages"])
        # Subagent: knowledge_researcher
        if "Vector Knowledge Researcher" in msgs:
            if not any(m.get("role") == "tool" for m in body["messages"]):
                return _completion_response(
                    tool_calls=[
                        {
                            "id": "sub_rag_1",
                            "type": "function",
                            "function": {
                                "name": "vector_search_knowledge",
                                "arguments": json.dumps(
                                    {"query": "SKIP LOCKED memory distillation"}
                                ),
                            },
                        }
                    ]
                )
            return _completion_response(
                content="Research finding: Vector uses SKIP LOCKED workers for memory jobs [ref:E1]."
            )
        # Subagent: report_writer
        if "Vector Report Writer" in msgs:
            if not any(m.get("role") == "tool" for m in body["messages"]):
                return _completion_response(
                    tool_calls=[
                        {
                            "id": "sub_write_1",
                            "type": "function",
                            "function": {
                                "name": "vector_write_workspace_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "reports/queue-brief.md",
                                        "content": "# Queue Brief\nSKIP LOCKED workers [ref:E1].\n",
                                    }
                                ),
                            },
                        }
                    ]
                )
            return _completion_response(content="Saved brief to reports/queue-brief.md [ref:E1].")

        # Parent coordinator agent
        tool_count = sum(1 for m in body["messages"] if m.get("role") == "tool")
        if tool_count == 0:
            return _completion_response(
                tool_calls=[
                    {
                        "id": "parent_del_1",
                        "type": "function",
                        "function": {
                            "name": "vector_delegate_subagent",
                            "arguments": json.dumps(
                                {
                                    "specialist": "knowledge_researcher",
                                    "task": "Find how Vector runs background memory jobs.",
                                }
                            ),
                        },
                    }
                ]
            )
        if tool_count == 1:
            return _completion_response(
                tool_calls=[
                    {
                        "id": "parent_del_2",
                        "type": "function",
                        "function": {
                            "name": "vector_delegate_subagent",
                            "arguments": json.dumps(
                                {
                                    "specialist": "report_writer",
                                    "task": "Write a brief to reports/queue-brief.md citing [ref:E1].",
                                }
                            ),
                        },
                    }
                ]
            )
        return _completion_response(
            content="Delegated research & drafting complete: SKIP LOCKED workers [ref:E1], saved to reports/queue-brief.md."
        )

    state["responder"] = responder
    resp = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Research how memory jobs work and save a brief.",
            "enable_memory": False,
            "enable_subagents": True,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "succeeded"
    assert [c["ref_id"] for c in data["citations"]] == ["E1"]
    assert "reports/queue-brief.md" in data["artifacts_written"]
    tool_names = [s["tool_name"] for s in data["steps"]]
    assert "vector_delegate_subagent" in tool_names
    assert "vector_search_knowledge" in tool_names
    assert "vector_write_workspace_file" in tool_names


async def test_plan_mode_and_goal_mode_iterative_verification(agent_env):
    platform, api, state = agent_env
    alice, source = await _source(api)
    await _upload(
        api,
        alice,
        source,
        "# Vector Plan\nPlan Mode runs read-only discovery before executing changes.",
        path="docs/plan.md",
    )
    await _drain(platform)

    # 1. Plan Mode (execute_plan=False -> status="planned" + saved plan artifact)
    state["responder"] = lambda body: _completion_response(
        content="1. Search Vector knowledge base for Plan Mode spec\n2. Summarize findings and save report"
    )
    plan_only = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Audit our Plan Mode spec",
            "mode": "plan",
            "execute_plan": False,
            "enable_memory": False,
        },
    )
    assert plan_only.status_code == 200, plan_only.text
    p_data = plan_only.json()
    assert p_data["status"] == "planned"
    assert len(p_data["plan"]) == 2
    assert p_data["plan"][0]["step_id"] == "S1"
    assert any(path.startswith("plans/plan-") for path in p_data["artifacts_written"])

    # 2. Goal Mode: Iteration 1 misses citation & marker -> Iteration 2 self-corrects and completes!
    goal_step = {"n": 0}

    def goal_responder(body: dict) -> httpx.Response:
        goal_step["n"] += 1
        if goal_step["n"] == 1:
            return _completion_response(
                tool_calls=[
                    {
                        "id": "goal_rag_1",
                        "type": "function",
                        "function": {
                            "name": "vector_search_knowledge",
                            "arguments": json.dumps({"query": "Plan Mode read-only discovery"}),
                        },
                    }
                ]
            )
        if goal_step["n"] == 2:
            # Deliberately omit [ref:E1] and [GOAL_COMPLETE] to trigger iteration 2 verification
            return _completion_response(content="Draft without citations yet.")
        # Iteration 2 receives verification feedback and fixes it
        assert "Verification feedback" in json.dumps(body["messages"])
        return _completion_response(
            content="Plan Mode performs read-only discovery before execution [ref:E1].\n[GOAL_COMPLETE]"
        )

    state["responder"] = goal_responder
    goal_res = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Verify how Plan Mode works with citations.",
            "mode": "goal",
            "max_goal_iterations": 3,
            "enable_memory": False,
        },
    )
    assert goal_res.status_code == 200, goal_res.text
    g_data = goal_res.json()
    assert g_data["status"] == "succeeded"
    assert g_data["iterations"] == 2
    assert "[GOAL_COMPLETE]" not in g_data["answer"]
    assert [c["ref_id"] for c in g_data["citations"]] == ["E1"]
    assert all(step["status"] == "done" for step in g_data["plan"])


async def test_async_memory_queue_and_background_agent_task_queue(agent_env):
    platform, api, state = agent_env
    alice = {"X-User-ID": "queue_alice_" + uuid4().hex[:8]}
    bob = {"X-User-ID": "queue_bob_" + uuid4().hex[:8]}

    def responder(body: dict) -> httpx.Response:
        msgs = json.dumps(body["messages"])
        # Agno MemoryManager background call invokes add_memory tool
        if "add_memory" in json.dumps(body.get("tools") or []):
            if not any(m.get("role") == "tool" for m in body["messages"]):
                return _completion_response(
                    tool_calls=[
                        {
                            "id": "mem_add_1",
                            "type": "function",
                            "function": {
                                "name": "add_memory",
                                "arguments": json.dumps(
                                    {
                                        "memory": "Alice leads the Vector payments platform.",
                                        "topics": ["role", "payments"],
                                    }
                                ),
                            },
                        }
                    ]
                )
            return _completion_response(content="Memory updated.")
        if "background goal" in msgs.lower():
            return _completion_response(
                content="Background task completed cleanly.\n[GOAL_COMPLETE]"
            )
        return _completion_response(content="Got it! Remembered your payments leadership role.")

    state["responder"] = responder

    # 1. Chat turn with async_memory=True returns memory_job_id without hot-path MemoryManager call
    chat = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=alice,
        json={
            "message": "Hi, I lead the Vector payments platform.",
            "enable_memory": True,
            "async_memory": True,
        },
    )
    assert chat.status_code == 200, chat.text
    mem_job_id = chat.json()["memory_job_id"]
    assert mem_job_id is not None

    # Drain PG SKIP LOCKED worker -> MemoryManager distills & saves memory
    await _drain(platform)
    mems = await api.get(f"{AGENT_PREFIX}/memories", headers=alice)
    assert mems.status_code == 200
    assert any("payments platform" in m["memory"] for m in mems.json())

    # 2. Submit background Agent task -> 202 -> drain -> inspect persisted result
    submitted = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=alice,
        json={
            "message": "Run background goal check",
            "mode": "goal",
            "enable_memory": False,
        },
    )
    assert submitted.status_code == 202, submitted.text
    task_id = submitted.json()["task_id"]
    assert submitted.json()["status"] == "pending"

    # Bob cannot inspect or cancel Alice's task
    assert (await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=bob)).status_code == 404
    assert (await api.delete(f"{AGENT_PREFIX}/tasks/{task_id}", headers=bob)).status_code == 404

    await _drain(platform)
    done = await api.get(f"{AGENT_PREFIX}/tasks/{task_id}", headers=alice)
    assert done.status_code == 200
    d_body = done.json()
    assert d_body["status"] == "succeeded"
    assert d_body["result"]["answer"] == "Background task completed cleanly."

    # 3. Cancel a pending task before worker runs
    pending = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=alice,
        json={"message": "Task to cancel", "enable_memory": False},
    )
    cancel_id = pending.json()["task_id"]
    cancelled = await api.delete(f"{AGENT_PREFIX}/tasks/{cancel_id}", headers=alice)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"


async def test_mcp_server_mcp_client_config_and_agent_os_team(agent_env, monkeypatch, tmp_path):
    platform, _, _ = agent_env
    owner = "mcp_user_" + uuid4().hex[:8]

    # 1. MCP Client config parsing enforces allow_stdio_mcp security gate
    platform.settings.mcp_servers_json = json.dumps(
        [
            {"name": "docs", "transport": "streamable-http", "url": "http://127.0.0.1:9001/mcp"},
            {"name": "browser", "transport": "stdio", "command": "npx @playwright/mcp@latest"},
        ]
    )
    platform.settings.allow_stdio_mcp = False
    parsed_safe = parse_mcp_servers(platform.settings)
    assert [c.name for c in parsed_safe] == ["docs"]
    platform.settings.allow_stdio_mcp = True
    parsed_all = parse_mcp_servers(platform.settings)
    assert [c.name for c in parsed_all] == ["docs", "browser"]
    platform.settings.mcp_servers_json = ""
    platform.settings.allow_stdio_mcp = False

    # 2. Vector MCP Server exposes all 7 tools and executes workspace write/list end-to-end
    mcp_server = create_vector_mcp_server(platform, default_user_id=owner)
    mcp_tools = await mcp_server.list_tools()
    mcp_tool_names = {t.name for t in mcp_tools}
    assert {
        "vector_search_knowledge",
        "vector_list_db_connections",
        "vector_get_db_schema",
        "vector_query_database",
        "vector_list_workspace_files",
        "vector_read_workspace_file",
        "vector_write_workspace_file",
    }.issubset(mcp_tool_names)

    await mcp_server.call_tool(
        "vector_write_workspace_file",
        {"path": "mcp-note.md", "content": "# Hello via MCP\n"},
    )
    listed = await mcp_server.call_tool(
        "vector_list_workspace_files", {"scope": "artifacts", "prefix": ""}
    )
    assert "mcp-note.md" in str(listed)

    # 3. AgentOS exposes BOTH vector-assistant and vector-team
    import os

    from cryptography.fernet import Fernet

    monkeypatch.setenv("VRAG_ENVIRONMENT", "test")
    monkeypatch.setenv("VRAG_ALLOW_DEBUG_HEADER", "true")
    monkeypatch.setenv("VRAG_DATABASE_URL", os.environ["VRAG_TEST_DATABASE_URL"])
    monkeypatch.setenv("VRAG_QDRANT_URL", os.environ["VRAG_TEST_QDRANT_URL"])
    monkeypatch.setenv("VRAG_FERNET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("VRAG_EMBEDDING_BASE_URL", "https://embed.test.invalid/v1")
    monkeypatch.setenv("VRAG_EMBEDDING_API_KEY", "smoke-embed-key")
    monkeypatch.setenv("VRAG_LLM_BASE_URL", "https://llm.test.invalid/v1")
    monkeypatch.setenv("VRAG_LLM_API_KEY", "smoke-llm-key")
    monkeypatch.setenv("VRAG_ORIGINALS_PATH", str(tmp_path / "originals"))

    os_app = create_agent_os_app(default_user_id="team-smoke")
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=os_app),
            base_url="http://agent-os",
        ) as client:
            teams = await client.get("/teams")
            assert teams.status_code == 200
            assert any(item.get("id") == "vector-team" for item in teams.json())
    finally:
        await os_app.state.platform.close()
