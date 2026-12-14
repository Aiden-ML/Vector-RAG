"""Isolate integration data on the configured PostgreSQL and Qdrant services."""

import asyncio
import os
import sys
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from qdrant_client import models as q
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from vector_rag.core.config import Settings
from vector_rag.core.embeddings import COLLECTION
from vector_rag.main import create_app
from vector_rag.models import Base, Document
from vector_rag.platform import Platform
from vector_rag.vectors import document_filter

if sys.platform == "win32":

    def pytest_asyncio_loop_factories(config, item):
        """Windows 的异步 PostgreSQL 客户端使用 Selector 事件循环。"""
        return {"selector": asyncio.SelectorEventLoop}


@pytest.fixture
async def isolated_database_url():
    """Give each integration case a private queue without starting another server."""
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip(
            "Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL to run integration tests"
        )
    base_url = make_url(os.environ["VRAG_TEST_DATABASE_URL"])
    schema = f"vector_test_{uuid4().hex}"
    admin = create_async_engine(base_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(schema))
        try:
            options = f"{base_url.query.get('options', '')} -csearch_path={schema}".strip()
            yield base_url.update_query_dict({"options": options}).render_as_string(
                hide_password=False
            )
        finally:
            async with admin.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True))
    finally:
        await admin.dispose()


@pytest.fixture
async def runtime(tmp_path, isolated_database_url):
    requests = []

    def embed(request: httpx.Request):
        import json

        data = json.loads(request.content)
        requests.extend(data["input"])
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
                "data": [
                    {"index": index, "embedding": [1.0] + [0.0] * 1023}
                    for index, _ in enumerate(
                        data["input"] if isinstance(data["input"], list) else [data["input"]]
                    )
                ],
            },
        )

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=isolated_database_url,
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="integration-fixture",
        embedding_base_url="https://test.invalid/v1",
        originals_path=tmp_path / "originals",
        external_db_cidrs="127.0.0.1/32",
    )
    platform = Platform(settings, transport=httpx.MockTransport(embed))
    try:
        async with platform.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await platform.ensure_vectors()
        try:
            yield platform, requests
        finally:
            async with platform.sessions() as session:
                documents = (await session.execute(select(Document.user_id, Document.id))).all()
            if documents:
                filters = q.Filter(should=[document_filter(user, doc) for user, doc in documents])
                await platform.vectors.client.delete(
                    COLLECTION, q.FilterSelector(filter=filters), wait=True
                )
    finally:
        await platform.close()


@pytest.fixture
async def api(runtime):
    platform, _ = runtime
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(platform)),
        base_url="http://test",
    ) as client:
        yield client
