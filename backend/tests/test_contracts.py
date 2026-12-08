"""Check production authentication and parser output that consumers depend on."""

import time
from io import BytesIO
from socket import socket
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi import Request
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from vector_rag.core.config import Settings
from vector_rag.main import create_app
from vector_rag.parsing import parse_original
from vector_rag.platform import Platform


def _production(**options):
    configuration = {
        "_env_file": None,
        "environment": "production",
        "allow_debug_header": False,
        "database_url": "postgresql+psycopg://fixture@localhost/vector_rag",
        "qdrant_url": "http://localhost:6333",
        "fernet_key": Fernet.generate_key().decode(),
        "embedding_api_key": "fixture",
        "embedding_base_url": "https://example.invalid/v1",
        "jwt_secret": "test-only-signing-secret-more-than-32-bytes",
    }
    return Settings(**(configuration | options))


def test_production_refuses_debug_or_missing_signing_secret():
    with pytest.raises(ValidationError):
        _production(allow_debug_header=True)
    with pytest.raises(ValidationError):
        _production(jwt_secret=None)


async def test_production_jwt_rejects_bad_issuer_and_debug_header():
    from fastapi import Depends

    from vector_rag.core.auth import get_user

    settings = _production()
    app = create_app(SimpleNamespace(settings=settings))
    app.add_api_route("/test/subject", lambda subject=Depends(get_user): {"subject": subject})
    claims = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": "alice",
        "exp": int(time.time()) + 60,
    }

    def token(claims):
        return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")

    async with httpx.AsyncClient(
        base_url="http://test", transport=httpx.ASGITransport(app=app)
    ) as client:
        debug = await client.get("/test/subject", headers={"X-User-ID": "alice"})
        assert debug.status_code == 401
        invalid = await client.get(
            "/test/subject",
            headers={"Authorization": "Bearer " + token(claims | {"iss": "other"})},
        )
        assert invalid.status_code == 401
        valid = await client.get(
            "/test/subject", headers={"Authorization": "Bearer " + token(claims)}
        )
        assert valid.json() == {"subject": "alice"}


def test_pdf_keeps_physical_page_numbers():
    writer = PdfWriter()
    for text in ("", "The second physical page\fcontains a paragraph."):
        page = writer.add_blank_page(width=500, height=300)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 50 200 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    output = BytesIO()
    writer.write(output)
    parsed = parse_original(output.getvalue(), "paper.pdf", 5000, 10)
    child = parsed.parents[0][1][0]
    assert child.locator.page_number == 2
    assert "second physical page contains a paragraph" in child.text


async def test_request_limit_applies_to_chunked_bodies():
    app = create_app(SimpleNamespace(settings=_production(max_upload_bytes=1024)))

    @app.post("/test/body")
    async def read_body(request: Request):
        return {"size": len(await request.body())}

    async def chunks():
        for _ in range(3):
            yield b"v" * 100_000

    async with httpx.AsyncClient(
        base_url="http://test", transport=httpx.ASGITransport(app=app)
    ) as client:
        response = await client.post("/test/body", content=chunks())
    assert response.status_code == 413
    assert response.json()["code"] == "request_limit"
    assert response.headers["X-Request-ID"] == response.json()["request_id"]


async def test_health_separates_liveness_from_qdrant_readiness(api, runtime):
    assert (await api.get("/health/ready")).status_code == 200
    platform, _ = runtime
    with socket() as unused:
        unused.bind(("127.0.0.1", 0))
        settings = platform.settings.model_copy(
            update={"qdrant_url": f"http://127.0.0.1:{unused.getsockname()[1]}"}
        )
        unavailable = Platform(settings)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(unavailable)),
                base_url="http://test",
            ) as client:
                assert (await client.get("/health/live")).status_code == 200
                for path in ("/health", "/health/ready"):
                    response = await client.get(path)
                    assert response.status_code == 503
                    assert response.json()["code"] == "dependency_unavailable"
        finally:
            await unavailable.close()


def test_code_source_directory_import_skips_non_code_files(tmp_path, monkeypatch, capsys):
    from vector_rag.import_dir import main

    (tmp_path / "app.py").write_text("print('Vector')", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Vector", encoding="utf-8")
    (tmp_path / "sample.txt").write_text("Text", encoding="utf-8")
    requests = []

    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"kind": "code"})
        requests.append(request.read())
        return httpx.Response(202, json={"status": "pending"})

    original_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    monkeypatch.setattr(
        "sys.argv", ["vector-import", str(tmp_path), "source", "--debug-user", "alice"]
    )
    main()
    assert len(requests) == 1 and b"app.py" in requests[0]
    assert "Submitted: 1. Failed: 0." in capsys.readouterr().out
