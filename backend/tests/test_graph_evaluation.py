"""验证图关系、数据集对照和不依赖独立评测进程的 Worker。"""

import json
from uuid import UUID, uuid4

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from qdrant_client.models import FieldCondition, Filter, MatchValue
from sqlalchemy import select
from test_ingestion import _drain, _source, _upload

from vector_rag.core.embeddings import COLLECTION
from vector_rag.eval_center.contracts import VectorSpanRecord, VectorTraceSummary
from vector_rag.eval_center.langfuse import record_langfuse_span
from vector_rag.graph_index import GRAPH_COLLECTION
from vector_rag.models import RagRelationship
from vector_rag.vectors import document_filter
from vector_rag.worker import run_once

RAG = "/v1/rag"
EVAL = "/v1/eval"
CATALOG = "/v1/data"


async def test_worker_maintains_graph_through_document_lifecycle(api, runtime, monkeypatch):
    platform, _ = runtime
    monkeypatch.setattr(platform.settings, "graph_extraction_enabled", True)
    statements = {
        "Alder Project uses Beacon Hub.": ("Alder Project", "uses", "Beacon Hub"),
        "Beacon Hub archives to Cedar Vault.": ("Beacon Hub", "archives_to", "Cedar Vault"),
        "Beacon Hub archives to Maple Vault.": ("Beacon Hub", "archives_to", "Maple Vault"),
    }

    async def complete(messages, **options):
        chunks = json.loads(messages[-1]["content"])
        quote = next(quote for quote in statements if quote in chunks[0])
        subject, predicate, target = statements[quote]
        subject_type, object_type = (
            ("project", "system") if predicate == "uses" else ("system", "vault")
        )
        return json.dumps(
            {
                "relationships": [
                    dict(
                        chunk=0,
                        subject=subject,
                        predicate=predicate,
                        object=target,
                        quote=quote,
                        subject_type=subject_type,
                        object_type=object_type,
                    ),
                    dict(
                        chunk=0,
                        subject=subject,
                        predicate="uses",
                        object="Made Up",
                        quote=f"{subject} uses Made Up.",
                    ),
                    dict(
                        chunk=0,
                        subject=subject,
                        predicate=predicate,
                        object=target,
                        quote=quote,
                        subject_type="vault",
                        object_type="project",
                    ),
                ]
            }
        ), None

    monkeypatch.setattr(platform.rag.llm, "complete", complete)
    owner, source = await _source(api)
    configured = await api.patch(
        f"{CATALOG}/sources/{source}",
        headers=owner,
        json={
            "config": {
                "graph_ontology": {
                    "relations": {
                        "uses": {"subject_type": "project", "object_type": "system"},
                        "archives_to": {"subject_type": "system", "object_type": "vault"},
                    }
                }
            }
        },
    )
    assert configured.is_success, configured.text
    other, _ = await _source(api)
    seed, old = [
        await _upload(
            api, owner, source, quote + " " + "Reference details. " * 20, path=f"fact-{index}.md"
        )
        for index, quote in enumerate(list(statements)[:2])
    ]

    async def search(headers=owner):
        result = await api.post(
            f"{RAG}/search",
            headers=headers,
            json={
                "query": "Where are records from Alder Project archived?",
                "mode": "graph",
            },
        )
        assert result.is_success, result.text
        return result.json()

    def terminal_targets(result):
        return {
            evidence["graph_path"][-1]["related_key"]
            for evidence in result["evidences"]
            if len(evidence["graph_path"]) == 2
        }

    await _drain(platform)
    async with platform.sessions() as session:
        edges = list(await session.scalars(select(RagRelationship)))
    assert {edge.relation for edge in edges} == {"fact:uses", "fact:archives_to"}
    assert len(edges) == 2
    result = await search()
    assert result["trace"]["graph_candidate_count"] == 2
    assert terminal_targets(result) == {"cedar vault"}
    assert (await search(other))["evidences"] == []
    semantic = await api.post(
        f"{RAG}/search",
        headers=owner,
        json={
            "query": "Where is the initiative archived?",
            "mode": "graph",
            "graph_options": {
                "concepts": ["initiative"],
                "seed_types": ["project"],
                "predicates_by_hop": [["uses"], ["archives_to"]],
            },
        },
    )
    assert semantic.is_success, semantic.text
    assert semantic.json()["trace"]["graph_seed_count"] == 1
    assert terminal_targets(semantic.json()) == {"cedar vault"}
    reverse = await api.post(
        f"{RAG}/search",
        headers=owner,
        json={
            "query": "Which project is linked to Cedar Vault?",
            "mode": "graph",
            "graph_options": {
                "direction": "incoming",
                "seed_types": ["vault"],
                "predicates_by_hop": [["archives_to"], ["uses"]],
            },
        },
    )
    assert reverse.is_success, reverse.text
    assert any(
        [step["traversal_direction"] for step in item["graph_path"]] == ["incoming", "incoming"]
        for item in reverse.json()["evidences"]
    )

    replacement = await _upload(
        api,
        owner,
        source,
        "Beacon Hub archives to Maple Vault. " + "New reference details. " * 20,
        path="fact-1.md",
    )
    assert (replacement["doc_id"], replacement["version"]) == (old["doc_id"], 2)
    assert await run_once(platform)  # 新版关系与向量已经暂存，尚未发布。
    assert terminal_targets(await search()) == {"cedar vault"}
    await _drain(platform)
    result = await search()
    assert terminal_targets(result) == {"maple vault"}
    assert {
        entry["version"] for entry in result["evidences"] if entry["doc_id"] == old["doc_id"]
    } == {2}
    filters = document_filter(owner["X-User-ID"], UUID(old["doc_id"]))
    points, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert {
        (point.payload["meta"]["version"], point.payload["meta"]["is_active"]) for point in points
    } == {(1, False), (2, True)}

    response = await api.delete(f"{CATALOG}/documents/{old['doc_id']}", headers=owner)
    assert response.status_code == 202, response.text
    result = await search()
    assert not terminal_targets(result)
    assert {entry["doc_id"] for entry in result["evidences"]} == {seed["doc_id"]}
    await _drain(platform)
    points, _ = await platform.vectors.client.scroll(COLLECTION, scroll_filter=filters)
    assert points == []
    entity_count = await platform.vectors.client.count(
        GRAPH_COLLECTION,
        count_filter=Filter(
            must=[
                FieldCondition(key="user_id", match=MatchValue(value=owner["X-User-ID"])),
                FieldCondition(key="doc_id", match=MatchValue(value=old["doc_id"])),
            ]
        ),
    )
    assert entity_count.count == 0
    async with platform.sessions() as session:
        assert {edge.related_key for edge in await session.scalars(select(RagRelationship))} == {
            "beacon hub"
        }
    response = await api.delete(f"{CATALOG}/sources/{source}", headers=owner)
    assert response.status_code == 202, response.text
    assert (await search())["evidences"] == []
    await _drain(platform)
    async with platform.sessions() as session:
        assert not list(await session.scalars(select(RagRelationship)))
    points, _ = await platform.vectors.client.scroll(
        COLLECTION, scroll_filter=document_filter(owner["X-User-ID"], UUID(seed["doc_id"]))
    )
    assert points == []


async def test_graph_retrieval_and_frozen_dataset_runs_without_external_evaluation(api, runtime):
    platform, _ = runtime
    assert platform.settings.phoenix_api_url is None
    assert platform.settings.phoenix_collector_endpoint is None
    owner, source = await _source(api)
    other, _ = await _source(api)
    order = await _upload(
        api,
        owner,
        source,
        "ORD-77 refers to signed agreement. The agreement ID is C-24.",
        path="order.md",
    )
    contract = await _upload(
        api,
        owner,
        source,
        "Remittance is required before the tenth business day after invoicing.",
        path="payment.md",
    )
    for index in range(7):
        await _upload(
            api,
            owner,
            source,
            f"ORD-77 order activity audit entry {index}.",
            path=f"audit-{index}.md",
        )
    await _drain(platform)

    async def evidence(doc_id, question):
        response = await api.post(
            f"{RAG}/search",
            headers=owner,
            json={"query": question, "filters": {"doc_ids": [doc_id]}},
        )
        assert response.is_success, response.text
        return response.json()["evidences"][0]

    def relationship(seed, neighbor, relation, result):
        return {
            "entity_key": seed,
            "related_key": neighbor,
            "relation": relation,
            **{key: result[key] for key in ("doc_id", "version", "chunk_id")},
        }

    order_id = order["doc_id"]
    contract_id = contract["doc_id"]
    batch = {
        "relationships": [
            {
                **relationship(
                    "ORD-77", "C-24", "order_contract", await evidence(order_id, "agreement")
                ),
                "entity_aliases": ["Northwind replenishment", "北风补货"],
            },
            relationship(
                "C-24", "PAY-10", "contract_clause", await evidence(contract_id, "remittance")
            ),
        ]
    }
    assert (await api.post(f"{RAG}/relationships", headers=other, json=batch)).status_code == 404
    created = await api.post(f"{RAG}/relationships", headers=owner, json=batch)
    assert created.status_code == 200, created.text
    assert created.json() == {"created": 2}
    assert (await api.post(f"{RAG}/relationships", headers=owner, json=batch)).json() == {
        "created": 0
    }

    question = "ORD-77 payment clause"
    graph_body = {"query": question, "mode": "graph"}
    response = await api.post(f"{RAG}/search", headers=owner, json=graph_body)
    assert response.status_code == 200, response.text
    results = response.json()
    assert results["trace"]["graph_candidate_count"] == 2
    matching = next(item for item in results["evidences"] if item["doc_id"] == contract_id)
    assert [step["relation"] for step in matching["graph_path"]] == [
        "order_contract",
        "contract_clause",
    ]
    assert [step["doc_id"] for step in matching["graph_path"]] == [order_id, contract_id]
    threshold = await api.post(
        f"{RAG}/search",
        headers=owner,
        json={
            **graph_body,
            "query": "ＯＲＤ－７７ payment clause",
            "min_score": 0.1,
            "candidate_k": 5,
        },
    )
    assert threshold.status_code == 200, threshold.text
    assert threshold.json()["trace"]["candidate_count"] <= 5
    assert threshold.json()["trace"]["graph_candidate_count"] == 2
    assert any(item["doc_id"] == contract_id for item in threshold.json()["evidences"])
    for query in ("What are Northwind replenishment payment terms?", "北风补货的付款条款是什么？"):
        named = await api.post(
            f"{RAG}/search",
            headers=owner,
            json={**graph_body, "query": query, "top_k": 2, "candidate_k": 2},
        )
        assert named.status_code == 200, named.text
        assert any(
            item["doc_id"] == contract_id and len(item["graph_path"]) == 2
            for item in named.json()["evidences"]
        )
    semantic = await api.post(
        f"{RAG}/search",
        headers=owner,
        json={
            **graph_body,
            "mode": "hybrid_graph",
            "query": "Procurement agreement remittance",
            "filters": {"doc_ids": [order_id]},
        },
    )
    assert semantic.status_code == 200, semantic.text
    assert semantic.json()["trace"]["graph_candidate_count"] == 1
    hidden = await api.post(f"{RAG}/search", headers=other, json=graph_body)
    assert hidden.json()["evidences"] == []
    filtered = await api.post(
        f"{RAG}/search", headers=owner, json={**graph_body, "filters": {"doc_ids": [contract_id]}}
    )
    assert filtered.json()["trace"]["graph_candidate_count"] == 0

    created = await api.post(
        f"{EVAL}/datasets",
        headers=owner,
        json={
            "name": "Order payment coverage",
            "cases": [
                {"question": question, "expected_doc_ids": [contract_id], "mode": "graph"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    dataset_id = created.json()["id"]
    assert (await api.get(f"{EVAL}/datasets", headers=other)).json() == []
    run_url = f"{EVAL}/datasets/{dataset_id}/runs"
    assert (await api.post(run_url, headers=other, json={})).status_code == 404
    run_ids = []
    for settings in ({"use_graph": False}, {}):
        queued = await api.post(run_url, headers=owner, json=settings)
        assert queued.status_code == 202, queued.text
        assert queued.json()["status"] == "pending"
        run_ids.append(queued.json()["eval_id"])
    await _drain(platform)
    compared = await api.get(
        f"{EVAL}/compare", headers=owner, params={"run_a": run_ids[0], "run_b": run_ids[1]}
    )
    assert compared.status_code == 200, compared.text
    comparison = compared.json()
    assert comparison["run_a"]["status"] == comparison["run_b"]["status"] == "succeeded"
    assert comparison["run_a"]["dataset_id"] == comparison["run_b"]["dataset_id"] == dataset_id
    assert comparison["run_b"]["metrics"]["recall_at_k"] == 1
    assert 0 <= comparison["run_a"]["metrics"]["recall_at_k"] <= 1
    assert "p95_latency_ms" in comparison["run_b"]["metrics"]

    decoy = await _upload(
        api,
        owner,
        source,
        "A second procurement record is stored for another team.",
        path="unrelated.md",
    )
    await _drain(platform)
    decoy_edge = relationship(
        "ORD-78", "C-25", "order_contract", await evidence(decoy["doc_id"], "procurement")
    )
    decoy_edge["entity_aliases"] = ["北风补货"]
    added_decoy = await api.post(
        f"{RAG}/relationships", headers=owner, json={"relationships": [decoy_edge]}
    )
    assert added_decoy.status_code == 200, added_decoy.text
    ambiguous = await api.post(
        f"{RAG}/search", headers=owner, json={**graph_body, "query": "北风补货的付款条款是什么？"}
    )
    assert ambiguous.json()["trace"]["graph_candidate_count"] == 0
    updated = await api.post(
        f"{RAG}/relationships",
        headers=owner,
        json={"relationships": [{**decoy_edge, "entity_aliases": []}]},
    )
    assert updated.json() == {"created": 0}
    resolved = await api.post(
        f"{RAG}/search", headers=owner, json={**graph_body, "query": "北风补货的付款条款是什么？"}
    )
    assert resolved.json()["trace"]["graph_candidate_count"] == 2

    assert (await api.delete(f"/v1/data/documents/{order_id}", headers=owner)).status_code == 202
    deleted = await api.post(f"{RAG}/search", headers=owner, json=graph_body)
    assert deleted.json()["trace"]["graph_candidate_count"] == 0


def test_graph_langfuse_child_exports_only_numeric_metadata():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    record_langfuse_span(
        provider,
        VectorTraceSummary(
            trace_id=uuid4(),
            otel_trace_id="local",
            kind="rag_search",
            status="succeeded",
            query="private question",
            mode="hybrid_graph",
            latency_ms=25,
        ),
        [
            VectorSpanRecord(
                span_name="rag.graph_retrieve",
                component="VectorGraphRetriever",
                duration_ms=12,
                attributes={"candidate_count": 2, "business_key": "private contract"},
            )
        ],
    )
    child, root = exporter.get_finished_spans()
    assert child.parent.span_id == root.context.span_id
    assert child.attributes["vector.graph.candidate_count"] == 2
    assert "private" not in str(dict(child.attributes) | dict(root.attributes))
    provider.shutdown()
