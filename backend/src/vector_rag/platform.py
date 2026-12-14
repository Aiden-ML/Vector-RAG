"""组装 API、Worker 和集成测试共用的运行依赖。"""

import httpx
from qdrant_client import AsyncQdrantClient

from .core.config import Settings
from .core.crypto import CredentialCipher
from .core.db import create_sessions
from .core.embeddings import EmbeddingClient, SparseEncoder
from .core.m3_embeddings import M3_COLLECTION, M3EmbeddingClient
from .graph_index import GraphEntityIndex
from .object_store import LocalObjectStore
from .vectors import VectorIndex


class Platform:
    """管理服务客户端，并在进程退出时关闭连接。"""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        worker: bool = False,
    ):
        self.settings = settings
        self.model_transport = transport
        self.engine, self.sessions = create_sessions(settings, worker=worker)
        self.http = httpx.AsyncClient(timeout=20, transport=transport, trust_env=False)
        key = settings.qdrant_api_key
        self.embedding = (
            M3EmbeddingClient(settings.bge_m3_model_path, settings.embedding_batch_size)
            if settings.bge_m3_model_path
            else EmbeddingClient(settings, transport)
        )
        self.vectors = VectorIndex(
            AsyncQdrantClient(
                url=settings.qdrant_url,
                api_key=key.get_secret_value() if key else None,
                timeout=10,
                check_compatibility=False,
                trust_env=False,
            ),
            settings.qdrant_url,
            key.get_secret_value() if key else None,
            collection=M3_COLLECTION if settings.bge_m3_model_path else None,
        )
        self.graph_entities = GraphEntityIndex(self.vectors.client)
        self.sparse = SparseEncoder()
        self.objects = LocalObjectStore(settings.originals_path)
        self.cipher = CredentialCipher(settings.fernet_key)
        self._rag = None
        self._agent = None
        self._telemetry = None
        self._eval_center = None

    @property
    def rag(self):
        """按需创建检索服务，避免 Worker 启动时加载暂时不用的组件。"""
        if self._rag is None:
            from .rag import VectorRAGService

            self._rag = VectorRAGService(self)
        return self._rag

    @property
    def agent(self):
        """按需创建 Agent 服务，复用当前运行环境的数据库引擎。"""
        if self._agent is None:
            from .agent import VectorAgentService

            self._agent = VectorAgentService(self)
        return self._agent

    @property
    def telemetry(self):
        """按需启动运行追踪和 OTLP 导出组件。"""
        if self._telemetry is None:
            from .eval_center import VectorTelemetryHub

            self._telemetry = VectorTelemetryHub(self)
        return self._telemetry

    @property
    def eval_center(self):
        """按需初始化批量评测和文档发布判定服务。"""
        if self._eval_center is None:
            from .eval_center import VectorEvaluationService

            self._eval_center = VectorEvaluationService(self)
        return self._eval_center

    async def ensure_vectors(self) -> None:
        """多个 Worker 串行初始化同一向量集合，允许安全重试。"""
        from .core.db import lock

        async with self.sessions.begin() as session:
            await lock(session, "qdrant-schema")
            await self.vectors.ensure()
            await self.graph_entities.ensure()

    async def close(self) -> None:
        """关闭外部客户端，发送剩余轨迹并释放 PostgreSQL 连接池。"""
        if self._telemetry is not None:
            self._telemetry.shutdown()
        if self._rag is not None:
            await self._rag.llm.close()
        await self.http.aclose()
        await self.embedding.close()
        await self.vectors.close()
        await self.vectors.client.close()
        await self.engine.dispose()
