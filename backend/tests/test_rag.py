"""Unit and live PG+Qdrant integration tests for Vector RAG (Haystack + Qdrant)."""

import asyncio
import hashlib
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from qdrant_client import models as q
from test_ingestion import PREFIX, _drain, _source, _upload

from vector_rag.core.config import Settings
from vector_rag.core.m3_embeddings import M3EmbeddingClient
from vector_rag.main import create_app
from vector_rag.platform import Platform
from vector_rag.rag.citations import VectorCitationVerifier, VectorPromptBuilder
from vector_rag.rag.contracts import VectorEvidence, VectorEvidenceLocator
from vector_rag.vectors import COLLECTION, VectorIndex, field

RAG_PREFIX = "/v1/rag"


async def test_m3_uses_only_dense_output(tmp_path):
    """即使模型同时导出词项权重，也只读取稠密向量。"""
    from unittest.mock import Mock

    import numpy as np

    model = M3EmbeddingClient(tmp_path, 1)
    tokens = SimpleNamespace(ids=[2], attention_mask=[1], type_ids=[0])
    tokenizer = Mock()
    tokenizer.encode_batch.return_value = [tokens]
    session = Mock()
    session.run.return_value = [np.ones((1, 1024))]
    model._runtime = tokenizer, session, ["input_ids"], ["dense_vecs"]
    assert await model.embed_query("测试") == [1.0] * 1024
    assert session.run.call_args.args[0] == ["dense_vecs"]


@pytest.mark.parametrize(("prefetch", "depth"), [(None, 50), (100, 100)])
async def test_hybrid_rrf_uses_both_filtered_routes(prefetch, depth):
    """两路预取共享权限条件，候选总数只受融合池上限控制。"""
    client = AsyncMock()
    client.query_points.return_value = SimpleNamespace(points=[])
    filters = q.Filter(must=[field("user_id", "test-owner")])
    await VectorIndex(client, "http://127.0.0.1:56333").hybrid(
        [1.0],
        q.SparseVector(indices=[0], values=[1.0]),
        filters,
        50,
        prefetch_k=prefetch,
        return_embedding=False,
    )
    call = client.query_points.await_args
    assert call.args[0] == COLLECTION
    assert call.kwargs["query"].fusion == q.Fusion.RRF
    assert call.kwargs["limit"] == 50
    routes = call.kwargs["prefetch"]
    assert [route.limit for route in routes] == [depth, depth]
    assert all(route.filter == filters for route in routes)
    assert len({route.using for route in routes}) == 2


def _deterministic_vector(text: str) -> list[float]:
    """Produce a deterministic, non-zero 1024-d unit-ish vector sensitive to key tokens."""
    vec = [0.0] * 1024
    lower = text.lower()
    for token in lower.split():
        bucket = int(hashlib.md5(token.encode()).hexdigest(), 16) % 1024
        vec[bucket] += 1.0
    if not any(vec):
        vec[0] = 1.0
    return vec


def test_rag_config_rejects_partial_llm_or_rerank_settings():
    base = {
        "_env_file": None,
        "environment": "test",
        "allow_debug_header": True,
        "database_url": "postgresql+psycopg://vector:pw@127.0.0.1:55432/vector_rag",
        "qdrant_url": "http://127.0.0.1:56333",
        "fernet_key": Fernet.generate_key().decode(),
        "embedding_base_url": "https://embed.invalid/v1",
        "embedding_api_key": "embed-key",
    }
    with pytest.raises(ValueError):
        Settings(**base, llm_base_url="https://llm.invalid/v1")
    with pytest.raises(ValueError):
        Settings(**base, llm_api_key="only-key")
    with pytest.raises(ValueError):
        Settings(**base, rerank_base_url="https://rerank.invalid/v1")
    with pytest.raises(ValueError):
        Settings(**base, rerank_api_key="only-key")
    with pytest.raises(ValueError):
        Settings(**base, llm_base_url="https://user:pass@llm.invalid/v1", llm_api_key="key")

    valid = Settings(
        **base,
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="llm-key",
        rerank_base_url="https://rerank.invalid/v1",
        rerank_api_key="rerank-key",
    )
    assert valid.rerank_concurrency == 1
    assert valid.rerank_abstention_threshold is None
    with pytest.raises(ValueError):
        Settings(**base, rerank_abstention_threshold=0.5)
    with pytest.raises(ValueError):
        Settings(
            **base,
            rerank_base_url="https://rank.invalid",
            rerank_api_key="test",
            rerank_abstention_threshold=float("nan"),
        )
    for invalid in (0, 3):
        with pytest.raises(ValueError):
            Settings(**base, rerank_concurrency=invalid)
    assert valid.llm_model == "deepseek-chat"
    assert valid.rerank_model == "Qwen/Qwen3-Reranker-0.6B"
    assert valid.rerank_timeout_seconds == 45


def test_citation_verifier_and_prompt_builder():
    doc_id, chunk_id, parent_id, source_id = uuid4(), uuid4(), uuid4(), uuid4()
    ev = VectorEvidence(
        ref_id="E1",
        chunk_id=chunk_id,
        parent_id=parent_id,
        doc_id=doc_id,
        source_id=source_id,
        source_type="code",
        version=2,
        score=0.88,
        content="def verify_token(): return True",
        parent_content="class Auth:\n    def verify_token():\n        return True",
        locator=VectorEvidenceLocator(file_path="src/auth.py", line_start=1, line_end=3),
    )

    msgs = VectorPromptBuilder.build_messages("How is token verified?", [ev])
    assert len(msgs) == 2
    assert "[ref:E1]" in msgs[1]["content"]
    assert "class Auth:" in msgs[1]["content"]

    status, cites, invalid, warns = VectorCitationVerifier.verify(
        "Vector validates tokens via verify_token [ref:E1].", [ev]
    )
    assert status == "succeeded"
    assert len(cites) == 1 and cites[0].chunk_id == chunk_id
    assert invalid == [] and warns == []

    status, cites, invalid, warns = VectorCitationVerifier.verify(
        "See [ref:E1] and fabricated [ref:E99].", [ev]
    )
    assert status == "partial"
    assert len(cites) == 1 and invalid == ["E99"]
    assert "invalid_citations_detected" in warns

    status, cites, invalid, warns = VectorCitationVerifier.verify("No citations here.", [ev])
    assert status == "partial" and "missing_citations" in warns

    status, _, _, _ = VectorCitationVerifier.verify(
        "No citations here.", [ev], strict_citations=False
    )
    assert status == "succeeded"

    status, cites, invalid, warns = VectorCitationVerifier.verify("Anything", [])
    assert status == "insufficient_evidence" and "no_visible_evidence" in warns


@pytest.fixture
async def rag_env(tmp_path):
    if not os.getenv("VRAG_TEST_DATABASE_URL") or not os.getenv("VRAG_TEST_QDRANT_URL"):
        pytest.skip(
            "Configure VRAG_TEST_DATABASE_URL and VRAG_TEST_QDRANT_URL to run RAG integration tests"
        )

    state = {
        "llm_calls": 0,
        "rerank_fail": False,
        "answer_text": "Vector uses advisory locks for atomic versions [ref:E1].",
        "rewrite_text": "PostgreSQL advisory lock atomic version allocation",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content)
        if path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    "data": [
                        {"index": idx, "embedding": _deterministic_vector(text)}
                        for idx, text in enumerate(
                            body["input"] if isinstance(body["input"], list) else [body["input"]]
                        )
                    ],
                },
            )
        if path.endswith("/rerank"):
            if state["rerank_fail"]:
                return httpx.Response(503, json={"error": "reranker overloaded"})
            docs = body["documents"]
            # Reverse order intentionally to prove reranking changes ordering
            ranked = [
                {"index": idx, "relevance_score": round(0.95 - (len(docs) - 1 - idx) * 0.1, 4)}
                for idx in reversed(range(len(docs)))
            ]
            return httpx.Response(200, json={"results": ranked[: body["top_n"]]})
        if path.endswith("/chat/completions"):
            state["llm_calls"] += 1
            if "Check the candidate answer" in body["messages"][0]["content"]:
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": '{"supported":true,"complete":true,"relations":[{"verdict":"SUPPORT","sentence_ids":["E1.S1"]}]}'
                                }
                            }
                        ]
                    },
                )
            is_rewrite = "query optimizer" in body["messages"][0]["content"]
            if body.get("stream"):
                parts = [state["answer_text"][:18], state["answer_text"][18:]]
                sse_lines = [
                    f"data: {json.dumps({'choices': [{'delta': {'content': part}}]})}\n\n"
                    for part in parts
                ]
                sse_lines.append(
                    f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 120, 'completion_tokens': 24, 'total_tokens': 144}})}\n\n"
                )
                sse_lines.append("data: [DONE]\n\n")
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content="".join(sse_lines).encode(),
                )
            text_out = state["rewrite_text"] if is_rewrite else state["answer_text"]
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": text_out}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                },
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url=os.environ["VRAG_TEST_DATABASE_URL"],
        qdrant_url=os.environ["VRAG_TEST_QDRANT_URL"],
        fernet_key=Fernet.generate_key().decode(),
        embedding_api_key="rag-embed-key",
        embedding_base_url="https://embed.test.invalid/v1",
        llm_base_url="https://llm.test.invalid/v1",
        llm_api_key="rag-llm-key",
        llm_model="deepseek-chat",
        rerank_base_url="https://rerank.test.invalid/v1",
        rerank_api_key="rag-rerank-key",
        rerank_model="BAAI/bge-reranker-v2-m3",
        originals_path=tmp_path / "originals",
        external_db_cidrs="127.0.0.1/32",
    )
    platform = Platform(settings, transport=httpx.MockTransport(handler))
    try:
        await platform.ensure_vectors()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(platform)),
            base_url="http://test",
        ) as client:
            yield platform, client, state
    finally:
        await platform.close()


async def test_rag_capabilities_and_search_modes_with_parent_hydration(rag_env):
    platform, api, _ = rag_env
    owner, file_source = await _source(api)
    code_resp = await api.post(
        f"{PREFIX}/sources", headers=owner, json={"name": "VectorRepo", "kind": "code"}
    )
    code_source = code_resp.raise_for_status().json()["id"]

    md_doc = await _upload(
        api,
        owner,
        file_source,
        "# Vector Architecture\nVector uses PostgreSQL advisory locks for atomic version allocation.\n\n"
        "# Qdrant Storage\nQdrant stores 1024-d dense vectors and BM25 sparse vectors.",
        path="docs/arch.md",
    )
    await _upload(
        api,
        owner,
        code_source,
        "def allocate_version(lock_key: str) -> int:\n"
        "    '''Allocate monotonic Vector document version with advisory lock.'''\n"
        "    return 1\n",
        path="src/versioning.py",
    )
    await _drain(platform)

    caps = await api.get(f"{RAG_PREFIX}/capabilities", headers=owner)
    assert caps.status_code == 200, caps.text
    caps_data = caps.json()
    assert caps_data["collection"] == "vector_chunks"
    assert caps_data["engine"] == "Vector RAG"
    assert caps_data["rerank_enabled"] is True and caps_data["llm_enabled"] is True
    assert set(caps_data["pipeline_components"]) == {
        "rewriter",
        "retriever",
        "hydrator",
        "reranker",
    }
    assert "rag-llm-key" not in caps.text and "rag-rerank-key" not in caps.text

    for mode in ("hybrid", "dense", "sparse"):
        resp = await api.post(
            f"{RAG_PREFIX}/search",
            headers=owner,
            json={
                "query": "PostgreSQL advisory lock atomic version",
                "mode": mode,
                "top_k": 5,
                "include_parent": True,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["trace"]["mode"] == mode
        assert data["trace"]["returned_count"] >= 1
        assert data["trace"]["parent_hydrated"] is True
        first = data["evidences"][0]
        assert first["ref_id"] == "E1"
        assert first["parent_content"] is not None
        assert first["locator"]["file_path"] in {"docs/arch.md", "src/versioning.py"}

    # Narrow by source_types=['code'] and disable parent hydration
    code_only = await api.post(
        f"{RAG_PREFIX}/search",
        headers=owner,
        json={
            "query": "allocate_version advisory lock",
            "mode": "hybrid",
            "include_parent": False,
            "filters": {"source_types": ["code"]},
        },
    )
    assert code_only.status_code == 200
    evs = code_only.json()["evidences"]
    assert len(evs) == 1
    assert evs[0]["source_type"] == "code"
    assert evs[0]["parent_content"] is None
    assert evs[0]["locator"]["file_path"] == "src/versioning.py"

    # Narrow by doc_ids
    doc_only = await api.post(
        f"{RAG_PREFIX}/search",
        headers=owner,
        json={
            "query": "Qdrant dense vectors",
            "filters": {"doc_ids": [md_doc["doc_id"]]},
        },
    )
    assert doc_only.status_code == 200
    assert all(item["doc_id"] == md_doc["doc_id"] for item in doc_only.json()["evidences"])


async def test_rag_user_isolation_version_switch_and_tombstone_double_check(rag_env):
    platform, api, _ = rag_env
    alice, source = await _source(api)
    bob = {"X-User-ID": "bob_" + uuid4().hex[:10]}

    v1 = await _upload(
        api,
        alice,
        source,
        "# Policy\nVector v1 secret keyword alpha_marker_9911.",
        path="policy.md",
    )
    await _drain(platform)

    # Bob must see zero results from Alice's knowledge base
    bob_res = await api.post(
        f"{RAG_PREFIX}/search", headers=bob, json={"query": "alpha_marker_9911"}
    )
    assert bob_res.status_code == 200
    assert bob_res.json()["evidences"] == []

    # Alice uploads v2 -> only v2 should be returned
    await _upload(
        api,
        alice,
        source,
        "# Policy\nVector v2 updated keyword beta_marker_8822.",
        path="policy.md",
    )
    await _drain(platform)
    v2_res = await api.post(
        f"{RAG_PREFIX}/search", headers=alice, json={"query": "beta_marker_8822"}
    )
    assert v2_res.status_code == 200
    assert v2_res.json()["evidences"]
    assert {item["version"] for item in v2_res.json()["evidences"]} == {2}

    # Soft delete in PG WITHOUT draining worker yet (Qdrant still has active points!)
    del_resp = await api.delete(f"{PREFIX}/documents/{v1['doc_id']}", headers=alice)
    assert del_resp.status_code == 202

    # PG visibility double-check MUST block the stale Qdrant points immediately!
    after_tombstone = await api.post(
        f"{RAG_PREFIX}/search", headers=alice, json={"query": "beta_marker_8822"}
    )
    assert after_tombstone.status_code == 200
    body = after_tombstone.json()
    assert body["trace"]["candidate_count"] >= 1
    assert body["trace"]["visible_count"] == 0
    assert body["evidences"] == []
    await _drain(platform)


async def test_rag_rerank_and_graceful_fallback(rag_env):
    platform, api, state = rag_env
    owner, source = await _source(api)
    await _upload(
        api, owner, source, "# DocA\nVector indexing pipeline details alpha guide.", path="a.md"
    )
    await _upload(api, owner, source, "# DocB\nVector indexing pipeline details beta.", path="b.md")
    await _drain(platform)

    base_res = await api.post(
        f"{RAG_PREFIX}/search",
        headers=owner,
        json={"query": "Vector indexing pipeline details alpha", "use_rerank": False, "top_k": 2},
    )
    base_ids = [item["chunk_id"] for item in base_res.json()["evidences"]]
    assert len(base_ids) == 2

    reranked = await api.post(
        f"{RAG_PREFIX}/search",
        headers=owner,
        json={"query": "Vector indexing pipeline details alpha", "use_rerank": True, "top_k": 2},
    )
    assert reranked.status_code == 200
    rr_data = reranked.json()
    assert rr_data["trace"]["rerank_applied"] is True
    assert [item["chunk_id"] for item in rr_data["evidences"]] == list(reversed(base_ids))
    assert rr_data["evidences"][0]["rerank_score"] is not None

    # Simulate transient rerank 503 -> must fall back safely to RRF with warning
    state["rerank_fail"] = True
    fallback = await api.post(
        f"{RAG_PREFIX}/search",
        headers=owner,
        json={"query": "Vector indexing pipeline details alpha", "use_rerank": True, "top_k": 2},
    )
    assert fallback.status_code == 200
    fb_data = fallback.json()
    assert fb_data["trace"]["rerank_applied"] is False
    assert "rerank_fallback" in fb_data["warnings"]
    assert [item["chunk_id"] for item in fb_data["evidences"]] == base_ids


async def test_threshold_blocks_low_scores_before_generation(rag_env):
    """边界分放行，低分不调用生成，精排故障不冒充证据不足。"""
    platform, api, state = rag_env
    owner, source = await _source(api)
    await _upload(api, owner, source, "Alpha indexing policy.", path="alpha.txt")
    await _drain(platform)
    request = {"query": "Alpha", "use_rerank": True}
    platform.settings.rerank_abstention_threshold = 0.95
    accepted = await api.post(f"{RAG_PREFIX}/search", headers=owner, json=request)
    assert accepted.raise_for_status().json()["trace"]["returned_count"] == 1
    platform.settings.rerank_abstention_threshold = 0.96
    blocked = await api.post(f"{RAG_PREFIX}/answer", headers=owner, json=request)
    result = blocked.raise_for_status().json()
    assert result["status"] == "insufficient_evidence"
    assert result["warnings"] == ["below_rerank_threshold"]
    assert not result["evidences"] and result["trace"]["returned_count"] == 0
    stream = await api.post(f"{RAG_PREFIX}/answer/stream", headers=owner, json=request)
    body = stream.raise_for_status().text
    assert "event: delta" not in body
    final = json.loads(body.split("event: final\ndata: ")[1].split("\n\n")[0])
    assert final["status"] == "insufficient_evidence"
    assert final["warnings"] == result["warnings"]
    assert state["llm_calls"] == 0
    state["rerank_fail"] = True
    failed = await api.post(f"{RAG_PREFIX}/answer", headers=owner, json=request)
    assert failed.status_code == 503
    assert state["llm_calls"] == 0


async def test_rag_rewrite_grounded_answer_citations_and_sse_stream(rag_env):
    platform, api, state = rag_env
    owner, source = await _source(api)
    await _upload(
        api,
        owner,
        source,
        "# Versioning\nVector uses PostgreSQL advisory locks for atomic version allocation.",
        path="versioning.md",
    )
    await _drain(platform)

    # 1. Grounded answer with query rewrite + valid citation
    ans = await api.post(
        f"{RAG_PREFIX}/answer",
        headers=owner,
        json={"query": "怎么分配版本号？", "rewrite_query": True, "use_rerank": True},
    )
    assert ans.status_code == 200, ans.text
    ans_data = ans.json()
    assert ans_data["status"] == "succeeded"
    assert ans_data["effective_query"] == state["rewrite_text"]
    assert len(ans_data["citations"]) == 1 and ans_data["citations"][0]["ref_id"] == "E1"
    assert ans_data["invalid_citations"] == []
    assert ans_data["usage"]["total_tokens"] == 120

    # 2. Fabricated citation degrades status to partial
    state["answer_text"] = "Claim with valid [ref:E1] and fake [ref:E99]."
    partial = await api.post(
        f"{RAG_PREFIX}/answer",
        headers=owner,
        json={"query": "atomic version", "strict_citations": False},
    )
    assert partial.status_code == 200
    p_data = partial.json()
    assert p_data["status"] == "partial"
    assert p_data["invalid_citations"] == ["E99"]
    assert "invalid_citations_detected" in p_data["warnings"]

    # 3. Empty user gets insufficient_evidence WITHOUT calling LLM
    empty_user = {"X-User-ID": "empty_" + uuid4().hex[:10]}
    calls_before = state["llm_calls"]
    no_ev = await api.post(f"{RAG_PREFIX}/answer", headers=empty_user, json={"query": "anything"})
    assert no_ev.status_code == 200
    assert no_ev.json()["status"] == "insufficient_evidence"
    assert state["llm_calls"] == calls_before

    # 4. SSE streaming answer with verified final citations
    state["answer_text"] = "Streamed Vector answer with verified citation [ref:E1]."
    async with api.stream(
        "POST",
        f"{RAG_PREFIX}/answer/stream",
        headers=owner,
        json={"query": "atomic version"},
    ) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        body = (await stream.aread()).decode()
    assert "event: evidences" in body
    assert "event: delta" in body
    assert "event: final" in body
    final_block = body.split("event: final\ndata: ")[1].split("\n\n")[0]
    final_json = json.loads(final_block)
    assert final_json["status"] == "succeeded"
    assert final_json["answer"] == state["answer_text"]
    assert len(final_json["citations"]) == 1 and final_json["citations"][0]["ref_id"] == "E1"
    assert final_json["usage"]["total_tokens"] == 144


async def test_rag_unconfigured_llm_fails_closed(api):
    owner, _ = await _source(api)
    r1 = await api.post(f"{RAG_PREFIX}/answer", headers=owner, json={"query": "hello"})
    r2 = await api.post(f"{RAG_PREFIX}/answer/stream", headers=owner, json={"query": "hello"})
    assert r1.status_code == 503 and r1.json()["code"] == "llm_unconfigured"
    assert r2.status_code == 503 and r2.json()["code"] == "llm_unconfigured"


async def test_ranker_serializes_requests_by_default():
    """多个调用同时抵达时，精排端点只处理一个请求。"""
    from pydantic import SecretStr

    from vector_rag.rag.clients import VectorRerankClient

    active = peak = 0

    async def handle(request):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.9}]})

    settings = Settings.model_construct(
        rerank_base_url="https://rank.invalid", rerank_api_key=SecretStr("test")
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        ranker = VectorRerankClient(settings, http)
        await asyncio.gather(*(ranker.rerank("query", ["text"], top_n=1) for _ in range(4)))
    assert peak == 1


async def test_account_capabilities_do_not_change_shared_model(rag_env, monkeypatch):
    """账户模型只在单次请求生效，下一位用户仍看到原配置。"""
    platform, api, _ = rag_env
    original = platform.rag.llm
    override = ("openai", "account-only", "https://model.invalid/v1", "test")
    resolve = AsyncMock(side_effect=[override, None])
    monkeypatch.setattr(platform.agent, "resolve_user_model", resolve)
    for owner, expected in [("alice", "account-only"), ("bob", original.model)]:
        response = await api.get(f"{RAG_PREFIX}/capabilities", headers={"X-User-ID": owner})
        assert response.raise_for_status().json()["llm_model"] == expected
        assert platform.rag.llm is original


async def test_rerank_override_supports_dashscope_and_reverts():
    """外部重排覆盖在单次请求内支持阿里云百炼 DashScope 原生协议，退出上下文后恢复本地默认。"""
    from vector_rag.rag.clients import RerankOverride, VectorRerankClient, use_rerank_override

    seen_payloads = []

    async def handle(request):
        seen_payloads.append((str(request.url), json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "output": {
                    "results": [
                        {"index": 1, "relevance_score": 0.96},
                        {"index": 0, "relevance_score": 0.12},
                    ]
                }
            },
        )

    settings = Settings.model_construct(rerank_base_url=None, rerank_api_key=None)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        ranker = VectorRerankClient(settings, http)
        assert not ranker.enabled
        override = RerankOverride(
            base_url="https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/rerank/text-rerank/text-rerank",
            api_key="test-ds-key",
            model="qwen3.7-text-rerank",
            protocol="dashscope",
        )
        with use_rerank_override(override):
            assert ranker.enabled
            assert ranker.model == "qwen3.7-text-rerank"
            ranked = await ranker.rerank("什么是排序模型", ["无关文档", "排序模型文档"], top_n=2)
        assert not ranker.enabled
        assert ranker.model is None
    assert ranked == [(1, 0.96), (0, 0.12)]
    assert seen_payloads[0][1]["input"]["query"] == "什么是排序模型"
    assert seen_payloads[0][1]["model"] == "qwen3.7-text-rerank"
