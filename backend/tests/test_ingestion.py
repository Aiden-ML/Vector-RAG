"""Verify parsing, source isolation, version allocation, and vector publication."""

import asyncio
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text

from vector_rag.core.embeddings import COLLECTION
from vector_rag.core.visibility import visible_chunk_ids
from vector_rag.indexing import index_document
from vector_rag.models import ProcessingJob
from vector_rag.parsing import QualityError, parse_original
from vector_rag.queue import LeaseLost, claim
from vector_rag.vectors import document_filter, field
from vector_rag.worker import run_once

PREFIX = "/v1/data"


def test_markdown_fence_and_headings():
    source = "# Guides\n\n## Config\n\nemail: admin@example.org\n\n\x60\x60\x60py\n# code, not heading\nprint('example')\n\x60\x60\x60\n"
    parsed = parse_original(source.encode(), "guide.md", 5000, 20)
    children = [child for _, blocks in parsed.parents for child in blocks]
    fenced = [child for child in children if child.text.startswith("\x60\x60\x60")]
    assert len(fenced) == 1
    assert fenced[0].locator.heading == "Guides / Config"
    assert (fenced[0].locator.line_start, fenced[0].locator.line_end) == (7, 10)
    assert parsed.report["redactions"] == {"email": 1}
    assert "admin@example.org" not in str(parsed)


def test_source_parser_keeps_full_symbols():
    source = "class Service:\n    def greet(self):\n        return 'hello'\n\n"
    source += "@decorate\ndef start():\n    return Service()\n"
    parsed = parse_original(source.encode(), "service.py", 5000, 20)
    parents = [parent for parent, _ in parsed.parents]
    assert parents[0].locator.line_start == 1 and parents[0].locator.line_end == 3
    assert parents[1].locator.line_start == 5 and parents[1].locator.line_end == 7
    assert "@decorate" in parents[1].text


@pytest.mark.parametrize(
    "content,path,code",
    [
        (b"", "empty.txt", "empty_original"),
        (b"broken PDF", "broken.pdf", "invalid_original"),
        (b"-------", "noise.txt", "low_quality_text"),
    ],
)
def test_quality_rejection(content, path, code):
    with pytest.raises(QualityError) as failure:
        parse_original(content, path, 5000, 20)
    assert failure.value.code == code
    assert failure.value.report["gate"] == "rejected"


async def _source(api):
    owner = {"X-User-ID": "u" + uuid4().hex}
    response = await api.post(
        f"{PREFIX}/sources", headers=owner, json={"name": "Docs", "kind": "file"}
    )
    assert response.status_code == 201, response.text
    return owner, response.json()["id"]


async def _upload(api, owner, source, body, path="guide.md", **data):
    response = await api.post(
        f"{PREFIX}/sources/{source}/documents",
        headers=owner,
        files={"file": (path, body)},
        data=data,
    )
    assert response.status_code == 202, response.text
    return response.json()


async def _drain(platform):
    async with asyncio.timeout(60):
        while True:
            if await run_once(platform):
                continue
            async with platform.sessions() as session:
                waiting = await session.scalar(
                    select(ProcessingJob.id)
                    .where(ProcessingJob.status.in_(["pending", "running"]))
                    .limit(1)
                )
            if waiting is None:
                return
            await asyncio.sleep(0.1)


async def test_concurrent_versions_exact_dedup_and_isolation(api, runtime):
    platform, _ = runtime
    owner, source = await _source(api)
    other = {"X-User-ID": "u" + uuid4().hex}
    requests = await asyncio.gather(
        *[
            _upload(api, owner, source, f"# version {index}\nEnough useful words for a paragraph.")
            for index in range(6)
        ]
    )
    assert sorted(item["version"] for item in requests) == list(range(1, 7))
    duplicates = await asyncio.gather(
        *[
            _upload(
                api,
                owner,
                source,
                "# stable\nAll concurrent uploads share one version.",
                path="stable.md",
            )
            for _ in range(5)
        ]
    )
    assert {item["version"] for item in duplicates} == {1}
    assert sum(item["deduplicated"] for item in duplicates) == 4
    doc = requests[0]["doc_id"]
    for path in (f"/sources/{source}", f"/documents/{doc}", f"/jobs/{requests[0]['job_id']}"):
        response = await api.get(PREFIX + path, headers=other)
        assert response.status_code == 404
        assert set(response.json()) == {"code", "message", "request_id"}
    assert (await api.get(f"{PREFIX}/documents", headers=other)).json() == []
    await _drain(platform)


async def test_incremental_skip_and_delete_projection(api, runtime):
    platform, embedded = runtime
    owner, source = await _source(api)
    first = await _upload(
        api, owner, source, "# Stable\nA unique stable paragraph.\n\n# Changed\nInitial paragraph."
    )
    await _drain(platform)
    assert len([value for value in embedded if "unique stable" in value]) == 1
    second = await _upload(
        api, owner, source, "# Stable\nA unique stable paragraph.\n\n# Changed\nChanged paragraph."
    )
    await _drain(platform)
    assert len([value for value in embedded if "unique stable" in value]) == 1
    versions = (
        await api.get(f"{PREFIX}/documents/{first['doc_id']}/versions", headers=owner)
    ).json()
    assert versions[0]["status"] == "published"
    assert versions[0]["skipped_chunks"] == 1
    filters = document_filter(owner["X-User-ID"], UUID(second["doc_id"]))
    points, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert {
        point.payload["meta"]["version"] for point in points if point.payload["meta"]["is_active"]
    } == {2}
    candidates = [
        (
            UUID(point.payload["meta"]["doc_id"]),
            point.payload["meta"]["version"],
            UUID(point.payload["meta"]["chunk_id"]),
        )
        for point in points
    ]
    async with platform.sessions() as session:
        assert await visible_chunk_ids(session, owner["X-User-ID"], candidates) == {
            chunk for _, version, chunk in candidates if version == 2
        }
        assert not await visible_chunk_ids(session, "another-user", candidates)
    response = await api.delete(f"{PREFIX}/documents/{first['doc_id']}", headers=owner)
    assert response.status_code == 202
    async with platform.sessions() as session:
        assert not await visible_chunk_ids(session, owner["X-User-ID"], candidates)
    await _drain(platform)
    points, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert points == []


@pytest.mark.parametrize(
    ("failed_operation", "expected_version"),
    [("publish", 1), ("deactivate_older", 2)],
)
async def test_project_failure_keeps_committed_version_searchable(
    api, runtime, monkeypatch, failed_operation, expected_version
):
    platform, _ = runtime
    monkeypatch.setattr(platform.settings, "max_attempts", 1)
    owner, source = await _source(api)
    first = await _upload(api, owner, source, "# Guide\nContent for the original version.")
    await _drain(platform)
    doc_id = UUID(first["doc_id"])
    doc_url = f"{PREFIX}/documents/{doc_id}"
    await _upload(api, owner, source, "# Guide\nContent for the replacement version.")
    assert await run_once(platform)  # Stage the replacement points.

    write_to_qdrant = getattr(platform.vectors, failed_operation)

    async def lose_response_after_write(*args):
        await write_to_qdrant(*args)
        raise OSError("Simulated interruption after Qdrant applied the write")

    async def searchable_versions():
        filters = document_filter(owner["X-User-ID"], doc_id)
        filters.must.extend([field("status", "published"), field("is_active", True)])
        points, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
        candidates = [
            (doc_id, point.payload["meta"]["version"], UUID(point.payload["meta"]["chunk_id"]))
            for point in points
        ]
        async with platform.sessions() as session:
            visible = await visible_chunk_ids(session, owner["X-User-ID"], candidates)
        return {version for _, version, point_id in candidates if point_id in visible}

    with monkeypatch.context() as fault:
        fault.setattr(platform.vectors, failed_operation, lose_response_after_write)
        assert await run_once(platform)

    assert (await api.get(doc_url, headers=owner)).json()["active_version"] == expected_version
    assert await searchable_versions() == {expected_version}

    response = await api.get(
        f"{PREFIX}/dashboard/jobs", headers=owner, params={"kind": "project", "status": "failed"}
    )
    response.raise_for_status()
    failed_job = next(job for job in response.json()["items"] if job["doc_id"] == str(doc_id))
    retry = await api.post(f"{PREFIX}/jobs/{failed_job['id']}/retry", headers=owner)
    assert retry.status_code == 202
    assert await searchable_versions() == {expected_version}

    await _drain(platform)
    assert (await api.get(doc_url, headers=owner)).json()["active_version"] == 2
    assert await searchable_versions() == {2}
    points, _ = await platform.vectors.client.scroll(
        COLLECTION, scroll_filter=document_filter(owner["X-User-ID"], doc_id)
    )
    assert {
        point.payload["meta"]["version"] for point in points if point.payload["meta"]["is_active"]
    } == {2}
    assert (await api.get(f"{PREFIX}/jobs/{failed_job['id']}", headers=owner)).json()[
        "status"
    ] == "succeeded"


async def test_index_never_sends_private_key_to_embeddings_or_qdrant(api, runtime):
    platform, embedded = runtime
    owner, source = await _source(api)
    sentinel = "synthetic-key-body-not-real"
    document = await _upload(
        api,
        owner,
        source,
        f"# Runbook\nSafe before\fand after.\n-----BEGIN PRIVATE KEY-----\n"
        f"{sentinel}\n-----END PRIVATE KEY-----\nRetain this text.\n",
    )
    await _drain(platform)
    url = f"{PREFIX}/documents/{document['doc_id']}/versions/1"
    report = await api.get(f"{url}/cleaning-report", headers=owner)
    assert report.json()["redactions"]["private_key"] == 1
    lineage = (await api.get(f"{url}/lineage", headers=owner)).json()
    parent_id = lineage["chunks"][0]["parent_id"]
    parent = (await api.get(f"{url}/parents/{parent_id}", headers=owner)).json()["content"]
    assert "Safe before and after." in parent
    points, _ = await platform.vectors.client.scroll(
        COLLECTION, scroll_filter=document_filter(owner["X-User-ID"], UUID(document["doc_id"]))
    )
    assert points and embedded
    for content in (parent, *embedded, *(point.payload["content"] for point in points)):
        assert sentinel not in content
        assert "-----BEGIN PRIVATE KEY-----" not in content


async def test_terminal_index_failure_cleans_partial_points_for_its_version(
    api, runtime, monkeypatch
):
    platform, _ = runtime
    monkeypatch.setattr(platform.settings, "max_attempts", 1)
    owner, source = await _source(api)
    first = await _upload(api, owner, source, "# Original\nPreserve the published version.")
    await _drain(platform)
    replacement = "\n\n".join(
        f"# Section {index}\nUnique replacement section text {index}." for index in range(70)
    )
    second = await _upload(api, owner, source, replacement)
    assert first["doc_id"] == second["doc_id"]
    doc_id = UUID(first["doc_id"])
    filters = document_filter(owner["X-User-ID"], doc_id)
    original_upsert = platform.vectors.upsert
    writes = 0

    async def fail_second_batch(points):
        nonlocal writes
        writes += 1
        async with platform.sessions() as session:
            lock_state = await session.scalar(
                text("""
                    SELECT activity.state
                    FROM pg_locks AS holder JOIN pg_stat_activity AS activity USING (pid)
                    CROSS JOIN (
                        SELECT hashtextextended(:document_lock, 0) AS hash
                    ) AS identity
                    WHERE holder.locktype = 'advisory' AND holder.granted
                      AND holder.classid::bigint = ((identity.hash >> 32) & 4294967295)
                      AND holder.objid::bigint = (identity.hash & 4294967295)
                """),
                {"document_lock": f"document:{owner['X-User-ID']}:{doc_id}"},
            )
        assert lock_state == "idle"
        if writes == 2:
            raise OSError("Simulated second-batch failure")
        await original_upsert(points)

    with monkeypatch.context() as fault:
        fault.setattr(platform.vectors, "upsert", fail_second_batch)
        assert await run_once(platform)
    assert writes == 2
    partial, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters, limit=100)
    assert sum(point.payload["meta"]["version"] == 2 for point in partial) == 64
    await _drain(platform)
    remaining, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert remaining and {point.payload["meta"]["version"] for point in remaining} == {1}
    retry = await api.post(f"{PREFIX}/jobs/{second['job_id']}/retry", headers=owner)
    assert retry.status_code == 202
    await _drain(platform)
    current = (await api.get(f"{PREFIX}/documents/{doc_id}", headers=owner)).json()
    assert current["status"] == "published" and current["active_version"] == 2


async def test_expired_lease_fencing_and_tombstone(api, runtime):
    platform, _ = runtime
    await _drain(platform)
    owner, source = await _source(api)
    item = await _upload(api, owner, source, "Enough words for the stale task.", path="lease.txt")
    async with platform.sessions.begin() as session:
        first = await claim(session, 90, 4)
    async with platform.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE processing_jobs SET lease_expires_at = clock_timestamp() - interval '1 second' "
                "WHERE id = :id"
            ),
            {"id": first.job_id},
        )
    async with platform.sessions.begin() as session:
        second = await claim(session, 90, 4)
    assert second.job_id == first.job_id and second.token == first.token + 1
    with pytest.raises(LeaseLost):
        await index_document(platform, first)
    assert (
        await api.delete(f"{PREFIX}/documents/{item['doc_id']}", headers=owner)
    ).status_code == 202
    with pytest.raises(LeaseLost):
        await index_document(platform, second)
    await _drain(platform)


async def test_reupload_same_path_revives_deleted_document_and_erases_old_version(api, runtime):
    platform, _ = runtime
    owner, source = await _source(api)
    first = await _upload(api, owner, source, "# Guide\nVersion one before delete.", path="ops.md")
    doc_id = UUID(first["doc_id"])
    await _drain(platform)
    assert (await api.delete(f"{PREFIX}/documents/{doc_id}", headers=owner)).status_code == 202
    # Immediately re-upload the same path before the worker runs the whole-doc delete job.
    revived = await _upload(api, owner, source, "# Guide\nVersion two revived.", path="ops.md")
    assert revived["doc_id"] == str(doc_id) and revived["version"] == 2
    assert revived["deduplicated"] is False
    await _drain(platform)
    state = (await api.get(f"{PREFIX}/documents/{doc_id}", headers=owner)).json()
    assert state["status"] == "published" and state["active_version"] == 2
    assert state["deleted_at"] is None
    points, _ = await platform.vectors.client.scroll(
        COLLECTION, scroll_filter=document_filter(owner["X-User-ID"], doc_id)
    )
    assert points and {point.payload["meta"]["version"] for point in points} == {2}
