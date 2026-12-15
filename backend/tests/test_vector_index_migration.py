"""验证格式迁移保持发布数据，并支持中断后重跑。"""

from uuid import uuid4

import pytest
from qdrant_client import models as q

from vector_rag import migrate_index, vectors


async def test_existing_index_migration_reuses_vectors_and_preserves_visibility(
    runtime, monkeypatch
):
    platform, _ = runtime
    suffix = uuid4().hex[:8]
    original_name, target_name = f"old_{suffix}", f"new_{suffix}"
    for module in (vectors, migrate_index):
        monkeypatch.setattr(module, "LEGACY_COLLECTION", original_name)
        monkeypatch.setattr(module, "COLLECTION", target_name)
    client = platform.vectors.client
    test_index = vectors.VectorIndex(client, platform.settings.qdrant_url)
    monkeypatch.setattr(platform, "vectors", test_index)

    owner = "migration-test"
    chunk_id, doc_id = uuid4(), uuid4()
    payload = {
        "user_id": owner,
        "chunk_id": str(chunk_id),
        "doc_id": str(doc_id),
        "version": 1,
        "is_active": True,
        "status": "published",
        "content": "Published contract clause.",
    }
    await client.create_collection(
        original_name,
        vectors_config={"dense": q.VectorParams(size=1024, distance=q.Distance.COSINE)},
        sparse_vectors_config={"bm25": q.SparseVectorParams(modifier=q.Modifier.IDF)},
    )
    try:
        await client.upsert(
            original_name,
            [
                q.PointStruct(
                    id=str(chunk_id),
                    payload=payload,
                    vector={
                        "dense": [1.0] + [0.0] * 1023,
                        "bm25": q.SparseVector(indices=[1], values=[1.0]),
                    },
                )
            ],
            wait=True,
        )
        with pytest.raises(RuntimeError, match="vector-migrate-index"):
            await platform.ensure_vectors()
        assert await migrate_index.migrate_vectors(platform) == 1
        assert await migrate_index.migrate_vectors(platform) == 0
        await platform.ensure_vectors()
        migrated = (await test_index.chunks([chunk_id]))[0]
        assert migrated.id == str(chunk_id)
        assert migrated.content == payload["content"]
        assert migrated.meta == {key: value for key, value in payload.items() if key != "content"}
        assert migrated.embedding == [1.0] + [0.0] * 1023
        assert migrated.sparse_embedding.indices == [1]
        await test_index.publish(owner, doc_id, 1, False)
        assert (await test_index.chunks([chunk_id]))[0].meta["is_active"] is False
        assert (await client.count(original_name, exact=True)).count == 1
    finally:
        await test_index.close()
        for name in (original_name, target_name):
            if await client.collection_exists(name):
                await client.delete_collection(name)
