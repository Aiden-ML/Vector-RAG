"""Assemble the runtime dependencies shared by API, worker and integration tests."""

import httpx
from qdrant_client import AsyncQdrantClient

from .core.config import Settings
from .core.crypto import CredentialCipher
from .core.db import create_sessions
from .core.embeddings import EmbeddingClient, SparseEncoder
from .object_store import LocalObjectStore
from .vectors import VectorIndex


class Platform:
    """Own the service clients and close them when the process exits."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        worker: bool = False,
    ):
        self.settings = settings
        self.engine, self.sessions = create_sessions(settings, worker=worker)
        self.http = httpx.AsyncClient(timeout=20, transport=transport, trust_env=False)
        key = settings.qdrant_api_key
        self.vectors = VectorIndex(
            AsyncQdrantClient(
                url=settings.qdrant_url,
                api_key=key.get_secret_value() if key else None,
                timeout=10,
                check_compatibility=False,
                trust_env=False,
            )
        )
        self.embedding = EmbeddingClient(settings, self.http)
        self.sparse = SparseEncoder()
        self.objects = LocalObjectStore(settings.originals_path)
        self.cipher = CredentialCipher(settings.fernet_key)
        self._rag = None
        self._agent = None
        self._telemetry = None
        self._eval_center = None

    @property
    def rag(self):
        """Lazily initialize the Vector RAG Haystack service so workers stay lightweight."""
        if self._rag is None:
            from .rag import VectorRAGService

            self._rag = VectorRAGService(self)
        return self._rag

    @property
    def agent(self):
        """Lazily initialize the Agno-backed Vector Agent service sharing platform.engine."""
        if self._agent is None:
            from .agent import VectorAgentService

            self._agent = VectorAgentService(self)
        return self._agent

    @property
    def telemetry(self):
        """Lazily initialize the full-link real-time telemetry and Phoenix OTLP hub."""
        if self._telemetry is None:
            from .eval_center import VectorTelemetryHub

            self._telemetry = VectorTelemetryHub(self)
        return self._telemetry

    @property
    def eval_center(self):
        """Lazily initialize the Ragas evaluation and version release-gate service."""
        if self._eval_center is None:
            from .eval_center import VectorEvaluationService

            self._eval_center = VectorEvaluationService(self)
        return self._eval_center

    async def ensure_vectors(self) -> None:
        """Serialize idempotent collection initialization across workers."""
        from .core.db import lock

        async with self.sessions.begin() as session:
            await lock(session, "qdrant-schema")
            await self.vectors.ensure()

    async def close(self) -> None:
        """Close outbound clients, flush telemetry spans, and dispose the PostgreSQL pool."""
        if self._telemetry is not None:
            self._telemetry.shutdown()
        await self.http.aclose()
        await self.vectors.client.close()
        await self.engine.dispose()
