"""Unit tests for Stage 1 peripheral frontend-alignment backend extensions."""

from vector_rag.agent.service import _active_user_model
from vector_rag.api_auth import hash_password, verify_password
from vector_rag.api_catalog import SourceConfig, SourceInput, SourceUpdate
from vector_rag.api_database import _apply_mask_value, _mask_query_result
from vector_rag.api_models import _key_hint, _validate_url
from vector_rag.main import create_app
from vector_rag.parsing import parse_original


def test_source_config_and_custom_chunk_size():
    cfg = SourceConfig(
        description="Tech docs", domain="engineering", chunk_size=512, chunk_overlap=64
    )
    src = SourceInput(name="Docs", kind="file", config=cfg)
    assert src.config is not None
    assert src.config.chunk_size == 512

    upd = SourceUpdate(config=SourceConfig(chunk_size=768))
    assert upd.name is None
    assert upd.config is not None and upd.config.chunk_size == 768

    sample = ("Paragraph line content for vector rag testing.\n" * 40).encode("utf-8")
    parsed_small = parse_original(
        sample, "notes.md", 100_000, 10, chunk_size=300, min_chunk_size=80, chunk_overlap=40
    )
    parsed_large = parse_original(sample, "notes.md", 100_000, 10)
    assert parsed_small.report["child_count"] >= parsed_large.report["child_count"]


def test_query_result_column_masking():
    assert _apply_mask_value("13812345678", "phone") == "138****5678"
    assert _apply_mask_value("alice@example.com", "email") == "al***@example.com"
    assert _apply_mask_value("张三丰", "name") == "张**"
    assert _apply_mask_value("secret", "mask_all") == "******"

    raw = {
        "columns": ["id", "phone", "email", "city"],
        "rows": [[1, "13812345678", "alice@example.com", "Shanghai"]],
    }
    governance = {
        "tables": {
            "public.users": {
                "columns": {
                    "phone": {"mask": "phone"},
                    "email": {"mask": "email"},
                }
            }
        }
    }
    masked = _mask_query_result(raw, governance)
    assert masked["rows"] == [[1, "138****5678", "al***@example.com", "Shanghai"]]


def test_model_url_validation_and_hint():
    assert _validate_url("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert _key_hint("sk-1234567890abcdef") == "sk-1...cdef"
    assert _key_hint("") is None


def test_app_registers_new_peripheral_routes():
    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert "/v1/models" in paths
    assert "/v1/models/probe" in paths
    assert "/v1/data/permissions" in paths
    assert "/v1/data/db-connections/probe-preview" in paths
    assert "/v1/data/db-connections/{conn_id}/governance" in paths
    assert "/v1/auth/register" in paths
    assert "/v1/auth/login" in paths
    assert "/v1/auth/me" in paths


def test_password_hashing_and_verification():
    hashed = hash_password("SecurePass123!")
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password("SecurePass123!", hashed) is True
    assert verify_password("WrongPass", hashed) is False


def test_active_user_model_contextvar_override_and_reset():
    assert _active_user_model.get() is None
    tok = _active_user_model.set(
        ("openai", "deepseek-reasoner", "https://api.deepseek.com/v1", "sk-live")
    )
    try:
        assert _active_user_model.get() == (
            "openai",
            "deepseek-reasoner",
            "https://api.deepseek.com/v1",
            "sk-live",
        )
    finally:
        _active_user_model.reset(tok)
    assert _active_user_model.get() is None


def test_anthropic_transport_converts_native_messages_and_errors():
    import asyncio
    import json

    import httpx

    from vector_rag.agent.anthropic_transport import AnthropicMessagesTransport

    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-api-key")
        captured["version"] = request.headers.get("anthropic-version")
        body = json.loads(request.content.decode("utf-8"))
        captured["body"] = body
        if body.get("model") == "fail-model":
            return httpx.Response(401, json={"error": {"message": "invalid api key"}})
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "model": body["model"],
                "content": [{"type": "text", "text": "Hello from native Anthropic"}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    async def run():
        inner = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        transport = AnthropicMessagesTransport(
            base_url="https://api.anthropic.com",
            api_key="sk-ant-test",
            inner_client=inner,
        )
        async with httpx.AsyncClient(transport=transport) as client:
            ok_resp = await client.post(
                "https://api.anthropic.com/v1/chat/completions",
                json={
                    "model": "claude-3-5-sonnet",
                    "messages": [
                        {"role": "system", "content": "Be concise"},
                        {"role": "user", "content": "Hi"},
                    ],
                },
            )
            assert ok_resp.status_code == 200
            assert captured["url"] == "https://api.anthropic.com/v1/messages"
            assert captured["api_key"] == "sk-ant-test"
            assert captured["version"] == "2023-06-01"
            assert (
                ok_resp.json()["choices"][0]["message"]["content"] == "Hello from native Anthropic"
            )

            err_resp = await client.post(
                "https://api.anthropic.com/v1/chat/completions",
                json={"model": "fail-model", "messages": [{"role": "user", "content": "Hi"}]},
            )
            assert err_resp.status_code == 401
        await inner.aclose()

    asyncio.run(run())


def test_session_to_detail_preserves_paused_approvals_and_clean_rag_history():
    from types import SimpleNamespace

    from vector_rag.agent.service import VectorAgentService

    svc = object.__new__(VectorAgentService)
    paused_req = SimpleNamespace(
        tool_execution=SimpleNamespace(
            tool_call_id="tc-1",
            tool_name="vector_query_database",
            tool_args={"sql": "SELECT 1"},
        ),
        confirmation_note=None,
    )
    rag_run = SimpleNamespace(
        run_id="run-rag",
        messages=[
            SimpleNamespace(
                role="user", content="[PREFETCHED_RAG_EVIDENCES] huge block...", created_at=1
            ),
        ],
        content="Grounded answer [ref:E1]",
        is_paused=False,
    )
    paused_run = SimpleNamespace(
        run_id="run-pause",
        messages=[SimpleNamespace(role="user", content="Run query", created_at=2)],
        is_paused=True,
        requirements=[paused_req],
    )
    session_obj = SimpleNamespace(
        session_id="sess-1",
        created_at=1,
        updated_at=2,
        session_data={
            "session_name": "Test",
            "run_display": {
                "run-rag": {
                    "user_message": "What is Vector?",
                    "answer": "Grounded answer [ref:E1]",
                    "evidences": [],
                    "citations": [{"ref_id": "E1"}],
                }
            },
        },
        runs=[rag_run, paused_run],
    )
    detail = svc._session_to_detail(session_obj)
    assert detail.messages[0].role == "user"
    assert detail.messages[0].content == "What is Vector?"
    assert detail.messages[1].role == "assistant"
    assert detail.messages[1].content == "Grounded answer [ref:E1]"
    assert detail.messages[1].citations == [{"ref_id": "E1"}]
    assert detail.pending_run_id == "run-pause"
    assert len(detail.pending_approvals) == 1
    assert detail.pending_approvals[0].tool_name == "vector_query_database"


def test_legacy_session_without_run_display_strips_internal_rag_evidence():
    from types import SimpleNamespace

    from vector_rag.agent.service import VectorAgentService

    svc = object.__new__(VectorAgentService)
    legacy_run = SimpleNamespace(
        run_id="legacy-1",
        messages=[
            SimpleNamespace(
                role="user",
                content=(
                    "请总结本季度财务风险\n\n"
                    "[Vector Pre-Retrieved Enterprise Evidence]\n"
                    "[ref:E1] secret internal evidence dump\n\n"
                    "Ground your answer in these [ref:E#] blocks."
                ),
                created_at=10,
            ),
            SimpleNamespace(
                role="assistant", content="财务风险集中在汇率波动 [ref:E1]。", created_at=11
            ),
        ],
        is_paused=False,
    )
    legacy_session = SimpleNamespace(
        session_id="legacy-sess",
        created_at=10,
        updated_at=11,
        session_data={"session_name": "Legacy"},
        runs=[legacy_run],
    )
    detail = svc._session_to_detail(legacy_session)
    assert detail.messages[0].content == "请总结本季度财务风险"
    assert "[Vector Pre-Retrieved Enterprise Evidence]" not in detail.messages[0].content
    assert detail.messages[1].content == "财务风险集中在汇率波动 [ref:E1]。"


def test_anthropic_transport_tools_and_stream_overloaded_error():
    import asyncio
    import json

    import httpx

    from vector_rag.agent.anthropic_transport import AnthropicMessagesTransport

    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured["body"] = body
        if body.get("stream"):
            sse = (
                'event: message_start\ndata: {"type":"message_start"}\n\n'
                'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
            ).encode("utf-8")
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse)
        return httpx.Response(
            200,
            json={
                "id": "msg_tool_1",
                "model": body["model"],
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_abc",
                        "name": "ping_tool",
                        "input": {"target": "db"},
                    }
                ],
                "usage": {"input_tokens": 12, "output_tokens": 8},
            },
        )

    async def run():
        inner = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        transport = AnthropicMessagesTransport(
            base_url="https://api.anthropic.com",
            api_key="sk-ant-test",
            inner_client=inner,
        )
        async with httpx.AsyncClient(transport=transport) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/chat/completions",
                json={
                    "model": "claude-3-5-sonnet",
                    "messages": [{"role": "user", "content": "ping db"}],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "ping_tool",
                                "description": "No-op ping",
                                "parameters": {
                                    "type": "object",
                                    "properties": {"target": {"type": "string"}},
                                },
                            },
                        }
                    ],
                },
            )
            assert resp.status_code == 200
            assert len(captured["body"]["tools"]) == 1
            assert captured["body"]["tools"][0]["name"] == "ping_tool"
            choice = resp.json()["choices"][0]
            assert choice["finish_reason"] == "tool_calls"
            assert len(choice["message"]["tool_calls"]) == 1
            assert choice["message"]["tool_calls"][0]["function"]["name"] == "ping_tool"

            stream_err_resp = await client.post(
                "https://api.anthropic.com/v1/chat/completions",
                json={
                    "model": "claude-3-5-sonnet",
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
            assert stream_err_resp.status_code == 502
            assert stream_err_resp.json()["error"]["type"] == "overloaded_error"
        await inner.aclose()

    asyncio.run(run())


def test_anthropic_transport_streams_incrementally_and_surfaces_midstream_error():
    import asyncio
    import json
    import time

    import httpx
    import pytest

    from vector_rag.agent.anthropic_transport import AnthropicMessagesTransport

    class DelayedTextStream(httpx.AsyncByteStream):
        def __init__(self, fail_midstream: bool = False):
            self.fail_midstream = fail_midstream

        async def __aiter__(self):
            yield (
                "event: message_start\n"
                'data: {"type":"message_start","message":{"id":"msg_live_1"}}\n\n'
            ).encode("utf-8")
            yield (
                "event: content_block_delta\n"
                'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"First chunk"}}\n\n'
            ).encode("utf-8")
            await asyncio.sleep(0.35)
            if self.fail_midstream:
                yield (
                    "event: error\n"
                    'data: {"type":"error","error":{"type":"overloaded_error","message":"Midstream overload"}}\n\n'
                ).encode("utf-8")
            else:
                yield (
                    "event: message_delta\n"
                    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n'
                ).encode("utf-8")
                yield ('event: message_stop\ndata: {"type":"message_stop"}\n\n').encode("utf-8")

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        fail_mid = "fail" in str(body.get("messages", []))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=DelayedTextStream(fail_midstream=fail_mid),
        )

    async def run():
        inner = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        transport = AnthropicMessagesTransport(
            base_url="https://api.anthropic.com",
            api_key="sk-ant-test",
            inner_client=inner,
        )
        async with httpx.AsyncClient(transport=transport) as client:
            start = time.monotonic()
            first_text_elapsed: float | None = None
            done_elapsed: float | None = None
            async with client.stream(
                "POST",
                "https://api.anthropic.com/v1/chat/completions",
                json={
                    "model": "claude-3-5-sonnet",
                    "stream": True,
                    "messages": [{"role": "user", "content": "stream test"}],
                },
            ) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:].strip()
                    if payload == "[DONE]":
                        done_elapsed = time.monotonic() - start
                        break
                    obj = json.loads(payload)
                    delta = obj["choices"][0]["delta"]
                    if delta.get("content") == "First chunk" and first_text_elapsed is None:
                        first_text_elapsed = time.monotonic() - start

            assert first_text_elapsed is not None
            assert done_elapsed is not None
            assert first_text_elapsed < 0.2, (
                f"First chunk buffered too long: {first_text_elapsed:.3f}s"
            )
            assert done_elapsed - first_text_elapsed >= 0.25

            # Mid-stream error after first chunk must abort stream rather than emit [DONE]
            with pytest.raises(httpx.RemoteProtocolError, match="overloaded_error"):
                async with client.stream(
                    "POST",
                    "https://api.anthropic.com/v1/chat/completions",
                    json={
                        "model": "claude-3-5-sonnet",
                        "stream": True,
                        "messages": [{"role": "user", "content": "fail midstream"}],
                    },
                ) as err_resp:
                    assert err_resp.status_code == 200
                    lines = []
                    async for line in err_resp.aiter_lines():
                        lines.append(line)
                    assert "data: [DONE]" not in lines
        await inner.aclose()

    asyncio.run(run())
