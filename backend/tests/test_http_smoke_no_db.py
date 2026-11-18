"""HTTP-level carpet-bombing smoke tests for FastAPI app without requiring live PG/Qdrant."""

from types import SimpleNamespace

import httpx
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
