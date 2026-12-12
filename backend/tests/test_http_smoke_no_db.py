"""HTTP-level carpet-bombing smoke tests for FastAPI app without requiring live PG/Qdrant."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet

from vector_rag.core.config import Settings
from vector_rag.main import create_app


def _make_stub_platform():
    settings = Settings(
        environment="development",
        allow_debug_header=False,
        database_url="postgresql+psycopg://u:p@127.0.0.1:55432/vector_rag",
        qdrant_url="http://127.0.0.1:56333",
        fernet_key=Fernet.generate_key().decode(),
        jwt_secret="s" * 40,
        embedding_base_url="https://embedding.example.invalid/v1",
        embedding_api_key="test-key",
    )
    return SimpleNamespace(settings=settings)


@pytest.mark.asyncio
async def test_health_live_and_cors_preflight():
    app = create_app(platform=_make_stub_platform())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        live = await client.get("/health/live")
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert "x-request-id" in live.headers

        preflight = await client.options(
            "/v1/data/sources",
            headers={
                "Origin": "http://localhost:3090",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-User-ID,Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3090"


@pytest.mark.asyncio
async def test_protected_routes_fail_closed_with_401():
    app = create_app(platform=_make_stub_platform())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for method, path in [
            ("GET", "/v1/data/sources"),
            ("GET", "/v1/data/dashboard/overview"),
            ("GET", "/v1/data/db-connections"),
            ("GET", "/v1/data/permissions"),
            ("GET", "/v1/models"),
            ("GET", "/v1/agent/sessions"),
            ("GET", "/v1/agent/invocations"),
            ("GET", "/v1/eval/runs"),
            ("GET", "/v1/auth/me"),
        ]:
            resp = await client.request(method, path)
            assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
            body = resp.json()
            assert body["code"] == "unauthorized"
            assert "request_id" in body


async def test_eval_assistant_routes_with_a_scoped_owner_and_the_saved_model():
    platform = _make_stub_platform()
    configuration_id = uuid4()
    calls = []

    async def resolve(user, *, configuration_id):
        if user == "model-owner":
            return (
                "openai",
                "saved-model",
                "https://model.example.invalid/v1",
                "test-provider-key",
            )
        return None

    def upstream(request):
        calls.append((request.headers["Authorization"], json.loads(request.content)["model"]))
        return httpx.Response(
            200, text="data: [DONE]\n\n", headers={"content-type": "text/event-stream"}
        )

    def auth(owner, purpose=None, model=None):
        claims = {
            "sub": owner,
            "iss": platform.settings.jwt_issuer,
            "aud": platform.settings.jwt_audience,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=1),
        }
        if purpose:
            claims["purpose"] = purpose
        if model:
            claims["model_configuration_id"] = str(model)
        token = jwt.encode(
            claims, platform.settings.jwt_secret.get_secret_value(), algorithm="HS256"
        )
        return {"Authorization": f"Bearer {token}"}

    platform.agent = SimpleNamespace(resolve_user_model=resolve)
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as model_http:
        platform.http = model_http
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)), base_url="http://testserver"
        ) as client:
            route = f"/v1/eval/assistant-model/{configuration_id}/chat/completions"
            body = {"model": "supplied-by-client", "stream": True}
            assert (
                await client.post(route, headers=auth("model-owner"), json=body)
            ).status_code == 403
            assert (
                await client.post(
                    route, headers=auth("another-owner", "phoenix-assistant"), json=body
                )
            ).status_code == 409
            other_selection = auth("model-owner", "phoenix-assistant", uuid4())
            assert (await client.post(route, headers=other_selection, json=body)).status_code == 403
            delegated = auth("model-owner", "phoenix-assistant", configuration_id)
            assert (await client.get("/v1/models", headers=delegated)).status_code == 401
            result = await client.post(route, headers=delegated, json=body)
            assert result.status_code == 200
            assert result.text == "data: [DONE]\n\n"
            assert calls == [("Bearer test-provider-key", "saved-model")]


def test_openapi_schema_has_complete_79_plus_routes():
    app = create_app(platform=_make_stub_platform())
    schema = app.openapi()
    paths = set(schema["paths"].keys())
    required = {
        "/health/live",
        "/v1/data/sources",
        "/v1/data/documents",
        "/v1/data/dashboard/overview",
        "/v1/data/dashboard/jobs",
        "/v1/data/db-connections",
        "/v1/data/db-connections/probe-preview",
        "/v1/data/db-connections/{conn_id}/governance",
        "/v1/data/db-connections/{conn_id}/tables",
        "/v1/data/permissions",
        "/v1/models",
        "/v1/models/probe",
        "/v1/models/{model_id}/probe",
        "/v1/rag/search",
        "/v1/rag/answer",
        "/v1/rag/answer/stream",
        "/v1/agent/chat",
        "/v1/agent/chat/stream",
        "/v1/agent/runs/{run_id}/continue",
        "/v1/agent/sessions",
        "/v1/agent/workspace/tree",
        "/v1/agent/tasks",
        "/v1/agent/memories",
        "/v1/eval/telemetry/summary",
        "/v1/eval/telemetry/stream",
        "/v1/eval/runs",
        "/v1/eval/compare",
        "/v1/eval/versions/{doc_id}/{version}/gate",
        "/v1/auth/register",
        "/v1/auth/login",
        "/v1/auth/me",
    }
    missing = required - paths
    assert not missing, f"Missing OpenAPI paths: {missing}"
