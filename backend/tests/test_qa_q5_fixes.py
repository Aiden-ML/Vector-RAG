"""Targeted regression tests for round-5 QA findings Q5-01 through Q5-08."""

import asyncio
import json
import os
import time
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from test_agent import AGENT_PREFIX, _completion_response, _grounding_response
from test_ingestion import _drain, _source, _upload
from test_rag import _deterministic_vector

from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.platform import Platform


@pytest.fixture
async def q5_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip("Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL")

    state = {"slow_started": asyncio.Event()}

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

            # Q5-02: slow turn to test concurrent DELETE during generation
            if "SLOW_DELETE_RACE" in msgs_str:
                state["slow_started"].set()
                time.sleep(0.35)
                return _completion_response(content="Slow generation completed.")

            # Q5-01 Phase 1: Plan planning pauses on workspace list
            if "READ-ONLY PLAN MODE" in msgs_str and "Q5_PLAN_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_q5_plan_ws",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_workspace_files",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                return _completion_response(content="1. Inspect workspace\n2. Write final report")

            # Q5-01 Phase 2: Plan execution pauses on workspace write
            if "Execute this approved plan" in msgs_str and "Q5_PLAN_SCENARIO" in msgs_str:
                called_names = {
                    tc.get("function", {}).get("name")
                    for m in messages
                    if m.get("role") == "assistant"
                    for tc in (m.get("tool_calls") or [])
                }
                if "vector_write_workspace_file" not in called_names:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_q5_plan_exec_write",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "plans/exec-out.md", "content": "plan exec body"}
                                    ),
                                },
                            }
                        ]
                    )
                return _completion_response(content="Executed approved plan completely.")

            # Q5-08: Goal mode pauses on write tool then emits [GOAL_COMPLETE]
            if "GOAL MODE" in msgs_str and "Q5_GOAL_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_q5_goal_write",
                                "type": "function",
                                "function": {
                                    "name": "vector_write_workspace_file",
                                    "arguments": json.dumps(
                                        {"path": "goal/deliverable.md", "content": "goal body"}
                                    ),
                                },
                            }
                        ]
                    )
                return _completion_response(
                    content="Goal deliverable saved cleanly.\n[GOAL_COMPLETE]"
                )

            # Q5-06: Knowledge search using default top_k (omitted from tool args)
            if "Q5_TOPK_SCENARIO" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_q5_topk",
                                "type": "function",
                                "function": {
                                    "name": "vector_search_knowledge",
                                    "arguments": json.dumps({"query": "Vector architecture"}),
                                },
                            }
                        ]
                    )
                return _completion_response(content="Found top evidence [ref:E1].")

            # Q5-03 / Q5-04 / Q5-05: single workspace list tool call
            if "Q5_SINGLE_TOOL" in msgs_str:
                if not tool_msgs:
                    return _completion_response(
                        tool_calls=[
                            {
                                "id": "tc_q5_single",
                                "type": "function",
                                "function": {
                                    "name": "vector_list_workspace_files",
                                    "arguments": "{}",
                                },
                            }
                        ]
                    )
                return _completion_response(content="Single tool approved and completed.")

            return _completion_response(content="Base turn ok.")
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="q5-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="q5-llm-key",
        llm_model="deepseek-chat",
        originals_path=tmp_path / "originals",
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


async def test_q5_01_plan_continue_both_planned_and_execute_plan(q5_env):
    _, api, _ = q5_env
    user = {"X-User-ID": "q501_" + uuid4().hex[:8]}

    # Path A: execute_plan=False -> pause in planning -> /continue -> status=planned + plan + artifact
    p1 = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Q5_PLAN_SCENARIO",
            "mode": "plan",
            "execute_plan": False,
            "permission_mode": "ask_every",
            "enable_memory": False,
        },
    )
    assert p1.status_code == 200 and p1.json()["status"] == "awaiting_approval"
    d1 = p1.json()
    c1 = await api.post(
        f"{AGENT_PREFIX}/runs/{d1['run_id']}/continue",
        headers=user,
        json={
            "session_id": d1["session_id"],
            "decisions": [
                {"tool_call_id": d1["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert c1.status_code == 200, c1.text
    cd1 = c1.json()
    assert cd1["status"] == "planned"
    assert cd1["permission_mode"] == "ask_every"
    assert len(cd1["plan"]) == 2
    assert any(a.startswith("plans/plan-") for a in cd1["artifacts_written"])

    # Path B: execute_plan=True -> pause in planning -> /continue -> enters Phase 2 & pauses on write -> /continue -> done
    p2 = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Q5_PLAN_SCENARIO",
            "mode": "plan",
            "execute_plan": True,
            "permission_mode": "ask_every",
            "enable_memory": False,
        },
    )
    assert p2.status_code == 200 and p2.json()["status"] == "awaiting_approval"
    d2 = p2.json()
    c2 = await api.post(
        f"{AGENT_PREFIX}/runs/{d2['run_id']}/continue",
        headers=user,
        json={
            "session_id": d2["session_id"],
            "decisions": [
                {"tool_call_id": d2["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert c2.status_code == 200, c2.text
    cd2 = c2.json()
    assert cd2["status"] == "awaiting_approval"
    assert cd2["permission_mode"] == "ask_every"
    assert cd2["pending_approvals"][0]["tool_name"] == "vector_write_workspace_file"
    assert len(cd2["plan"]) == 2

    c3 = await api.post(
        f"{AGENT_PREFIX}/runs/{cd2['run_id']}/continue",
        headers=user,
        json={
            "session_id": cd2["session_id"],
            "decisions": [
                {"tool_call_id": cd2["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert c3.status_code == 200, c3.text
    cd3 = c3.json()
    assert cd3["status"] == "succeeded"
    assert all(step["status"] == "done" for step in cd3["plan"])
    assert "plans/exec-out.md" in cd3["artifacts_written"]
    assert any(a.startswith("plans/plan-") for a in cd3["artifacts_written"])


async def test_q5_02_delete_session_during_inflight_generation_does_not_resurrect(q5_env):
    _, api, state = q5_env
    user = {"X-User-ID": "q502_" + uuid4().hex[:8]}

    base = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={"message": "Seed session", "enable_memory": False},
    )
    assert base.status_code == 200
    sid = base.json()["session_id"]

    async def _slow_turn():
        return await api.post(
            f"{AGENT_PREFIX}/chat",
            headers=user,
            json={"session_id": sid, "message": "SLOW_DELETE_RACE", "enable_memory": False},
        )

    async def _delete_while_running():
        await asyncio.wait_for(state["slow_started"].wait(), timeout=5.0)
        return await api.delete(f"{AGENT_PREFIX}/sessions/{sid}", headers=user)

    chat_res, del_res = await asyncio.gather(_slow_turn(), _delete_while_running())
    assert chat_res.status_code == 200
    assert del_res.status_code == 200 and del_res.json()["status"] == "deleted"

    # Session MUST stay deleted (404) and NOT be resurrected by the slow turn
    after = await api.get(f"{AGENT_PREFIX}/sessions/{sid}", headers=user)
    assert after.status_code == 404, after.text


async def test_q5_03_continue_without_permission_mode_inherits_original_tier(q5_env):
    _, api, _ = q5_env
    user = {"X-User-ID": "q503_" + uuid4().hex[:8]}

    paused = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Q5_SINGLE_TOOL",
            "mode": "auto",
            "permission_mode": "ask_every",
            "enable_memory": False,
        },
    )
    assert paused.status_code == 200
    pd = paused.json()
    assert pd["status"] == "awaiting_approval"

    # Omit permission_mode in /continue payload
    cont = await api.post(
        f"{AGENT_PREFIX}/runs/{pd['run_id']}/continue",
        headers=user,
        json={
            "session_id": pd["session_id"],
            "decisions": [
                {"tool_call_id": pd["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert cont.status_code == 200, cont.text
    assert cont.json()["permission_mode"] == "ask_every"


async def test_q5_04_q5_05_background_task_sync_past_50_and_cancel_awaiting_approval(q5_env):
    platform, api, _ = q5_env
    user = {"X-User-ID": "q504_" + uuid4().hex[:8]}

    # Task 1: awaits approval, then 55 newer tasks are created (Q5-04)
    t1 = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=user,
        json={"message": "Q5_SINGLE_TOOL", "permission_mode": "ask_every", "enable_memory": False},
    )
    assert t1.status_code == 202
    t1_id = t1.json()["task_id"]
    await _drain(platform)

    # Task 2: awaits approval and will be cancelled (Q5-05)
    t2 = await api.post(
        f"{AGENT_PREFIX}/tasks",
        headers=user,
        json={"message": "Q5_SINGLE_TOOL", "permission_mode": "ask_every", "enable_memory": False},
    )
    assert t2.status_code == 202
    t2_id = t2.json()["task_id"]
    await _drain(platform)

    # Push 55 extra tasks so t1 is older than the latest 50
    for i in range(55):
        r = await api.post(
            f"{AGENT_PREFIX}/tasks",
            headers=user,
            json={"message": f"filler {i}", "enable_memory": False},
        )
        assert r.status_code == 202

    # Q5-04: Continue old task 1 -> its detail MUST update past the 50-task backlog
    t1_detail = (await api.get(f"{AGENT_PREFIX}/tasks/{t1_id}", headers=user)).json()
    assert t1_detail["status"] == "awaiting_approval"
    res1 = t1_detail["result"]
    c1 = await api.post(
        f"{AGENT_PREFIX}/runs/{res1['run_id']}/continue",
        headers=user,
        json={
            "session_id": res1["session_id"],
            "decisions": [
                {"tool_call_id": res1["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert c1.status_code == 200, c1.text
    t1_after = (await api.get(f"{AGENT_PREFIX}/tasks/{t1_id}", headers=user)).json()
    assert t1_after["status"] == "succeeded"
    assert t1_after["result"]["status"] == "succeeded"

    # Q5-05: Cancel awaiting_approval task 2 -> DELETE returns cancelled AND GET returns cancelled
    del_t2 = await api.delete(f"{AGENT_PREFIX}/tasks/{t2_id}", headers=user)
    assert del_t2.status_code == 200 and del_t2.json()["status"] == "cancelled"
    t2_after = (await api.get(f"{AGENT_PREFIX}/tasks/{t2_id}", headers=user)).json()
    assert t2_after["status"] == "cancelled"
    assert t2_after["result"]["pending_approvals"] == []


async def test_q5_06_continue_preserves_original_top_k(q5_env):
    platform, api, _ = q5_env
    user, src = await _source(api)
    for i in range(1, 4):
        await _upload(
            api,
            user,
            src,
            f"# Doc {i}\nVector architecture detail number {i} with PG16 and Qdrant.\n".encode(),
            path=f"doc{i}.md",
        )
    await _drain(platform)

    paused = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Q5_TOPK_SCENARIO",
            "mode": "auto",
            "permission_mode": "ask_every",
            "top_k": 1,
            "enable_memory": False,
        },
    )
    assert paused.status_code == 200
    pd = paused.json()
    assert pd["status"] == "awaiting_approval"

    cont = await api.post(
        f"{AGENT_PREFIX}/runs/{pd['run_id']}/continue",
        headers=user,
        json={
            "session_id": pd["session_id"],
            "decisions": [
                {"tool_call_id": pd["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert cont.status_code == 200, cont.text
    cd = cont.json()
    assert cd["status"] == "succeeded"
    assert len(cd["evidences"]) == 1


async def test_q5_07_stream_chat_unknown_skill_returns_structured_error(q5_env):
    _, api, _ = q5_env
    user = {"X-User-ID": "q507_" + uuid4().hex[:8]}

    resp = await api.post(
        f"{AGENT_PREFIX}/chat/stream",
        headers=user,
        json={"message": "/skill:nonexistent_xyz test", "mode": "auto", "enable_memory": False},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json().get("code") == "invalid_skill"


async def test_q5_08_goal_continue_strips_goal_complete_marker_and_preserves_plan(q5_env):
    _, api, _ = q5_env
    user = {"X-User-ID": "q508_" + uuid4().hex[:8]}

    paused = await api.post(
        f"{AGENT_PREFIX}/chat",
        headers=user,
        json={
            "message": "Q5_GOAL_SCENARIO",
            "mode": "goal",
            "permission_mode": "auto",
            "enable_memory": False,
        },
    )
    assert paused.status_code == 200
    pd = paused.json()
    assert pd["status"] == "awaiting_approval"
    assert len(pd["plan"]) == 2

    cont = await api.post(
        f"{AGENT_PREFIX}/runs/{pd['run_id']}/continue",
        headers=user,
        json={
            "session_id": pd["session_id"],
            "decisions": [
                {"tool_call_id": pd["pending_approvals"][0]["tool_call_id"], "approved": True}
            ],
        },
    )
    assert cont.status_code == 200, cont.text
    cd = cont.json()
    assert cd["status"] == "succeeded"
    assert "[GOAL_COMPLETE]" not in cd["answer"]
    assert "Goal deliverable saved cleanly" in cd["answer"]
    assert len(cd["plan"]) == 2
    assert all(step["status"] == "done" for step in cd["plan"])
