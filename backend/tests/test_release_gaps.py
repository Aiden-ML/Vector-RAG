"""Integration coverage for previously missing delivery and remediation behavior."""

from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import update
from test_ingestion import PREFIX, _drain, _source, _upload

from vector_rag.core.embeddings import COLLECTION
from vector_rag.models import ParentChunk
from vector_rag.remediation import quarantine_private_keys
from vector_rag.vectors import document_filter


async def test_optional_page_totals_and_authenticated_metrics(api, runtime, monkeypatch):
    platform, _ = runtime
    owner, source = await _source(api)
    await _upload(api, owner, source, "Published content used to verify the reporting endpoints.")
    await _drain(platform)
    plain = await api.get(f"{PREFIX}/sources", headers=owner)
    assert isinstance(plain.json(), list)
    empty = await api.get(f"{PREFIX}/sources?offset=7&include_total=true", headers=owner)
    assert empty.json() == {"items": [], "total": 1}
    documents = await api.get(
        f"{PREFIX}/documents",
        headers=owner,
        params={"source_id": source, "include_total": "true"},
    )
    assert documents.json()["total"] == 1
    doc_id = documents.json()["items"][0]["id"]
    versions = await api.get(
        f"{PREFIX}/documents/{doc_id}/versions?include_total=true", headers=owner
    )
    assert versions.json()["total"] == 1
    connections = await api.get(f"{PREFIX}/db-connections?include_total=true", headers=owner)
    assert connections.json() == {"items": [], "total": 0}
    assert (await api.get("/metrics")).status_code == 404
    secret = "metrics-test-token-at-least-32-bytes"
    monkeypatch.setattr(platform.settings, "metrics_token", SecretStr(secret))
    assert (await api.get("/metrics")).status_code == 401
    metrics = await api.get("/metrics", headers={"Authorization": f"Bearer {secret}"})
    assert metrics.status_code == 200
    assert 'vector_document_versions{status="published"} 1' in metrics.text
    assert 'vector_jobs{status="succeeded"} 2' in metrics.text
    assert owner["X-User-ID"] not in metrics.text


async def test_evaluation_gate_allows_and_rejects_before_activation(api, runtime, monkeypatch):
    platform, _ = runtime
    secret = "evaluation-test-token-at-least-32-bytes"
    monkeypatch.setattr(platform.settings, "evaluation_enabled", True)
    monkeypatch.setattr(platform.settings, "evaluation_token", SecretStr(secret))
    owner, source = await _source(api)
    good = await _upload(api, owner, source, "# Guide\nA document waiting for evaluation.")
    doc = f"{PREFIX}/documents/{good['doc_id']}"
    await _drain(platform)
    assert (await api.get(doc, headers=owner)).json()["status"] == "evaluating"
    assert (await api.get(doc, headers=owner)).json()["active_version"] is None
    decision = {"evaluation_id": "run-ok", "passed": True}
    path = f"{doc}/versions/1/evaluation"
    assert (await api.post(path, headers=owner, json=decision)).status_code == 401
    evaluator = owner | {"X-Evaluation-Token": secret}
    accepted = await api.post(path, headers=evaluator, json=decision)
    assert accepted.status_code == 202
    assert (await api.post(path, headers=evaluator, json=decision)).json() == accepted.json()
    await _drain(platform)
    assert (await api.get(doc, headers=owner)).json()["active_version"] == 1

    await _upload(api, owner, source, "# Guide\nA replacement rejected by the evaluator.")
    await _drain(platform)
    rejected = await api.post(
        f"{doc}/versions/2/evaluation",
        headers=evaluator,
        json={"evaluation_id": "run-bad", "passed": False},
    )
    assert rejected.status_code == 202
    await _drain(platform)
    state = (await api.get(doc, headers=owner)).json()
    assert state["active_version"] == 1 and state["status"] == "failed"
    points, _ = await platform.vectors.client.scroll(
        COLLECTION,
        scroll_filter=document_filter(owner["X-User-ID"], UUID(good["doc_id"])),
    )
    assert points and {point.payload["meta"]["version"] for point in points} == {1}


async def test_historical_key_remediation_quarantines_and_erases_only_affected_version(
    api, runtime
):
    platform, _ = runtime
    owner, source = await _source(api)
    document = await _upload(api, owner, source, "Persist the immutable safe original.")
    await _drain(platform)
    user_id, doc_id = owner["X-User-ID"], UUID(document["doc_id"])
    synthetic_key = "-----BEGIN PRIVATE KEY-----\nsynthetic marker\n-----END PRIVATE KEY-----"
    async with platform.sessions.begin() as session:
        await session.execute(
            update(ParentChunk)
            .where(ParentChunk.user_id == user_id, ParentChunk.doc_id == doc_id)
            .values(content=synthetic_key)
        )
    filters = document_filter(user_id, doc_id)
    await platform.vectors.client.set_payload(
        COLLECTION, {"content": synthetic_key}, filters, wait=True
    )

    assert await quarantine_private_keys(platform) == 1
    assert await quarantine_private_keys(platform, apply=True) == 1
    assert await quarantine_private_keys(platform, apply=True) == 0
    url = f"{PREFIX}/documents/{doc_id}"
    state = (await api.get(url, headers=owner)).json()
    assert state["active_version"] is None and state["status"] == "failed"
    await _drain(platform)
    remaining, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert remaining == []
    rebuilt = await api.post(f"{url}/rebuild", headers=owner)
    assert rebuilt.status_code == 202
    await _drain(platform)
    assert (await api.get(url, headers=owner)).json()["active_version"] == 2
