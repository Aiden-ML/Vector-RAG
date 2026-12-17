"""回归验证模型可见证据、补查和发布前校验。"""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from agno.run.agent import RunEvent
from cryptography.fernet import Fernet

from vector_rag.agent import service as agent_service
from vector_rag.agent.answer_stream import AnswerStream
from vector_rag.agent.contracts import VectorAgentChatRequest, VectorResolvedInvocations
from vector_rag.agent.service import VectorAgentService, _verify_turn_citations
from vector_rag.agent.tools import VectorTurnLedger, build_vector_tools, format_evidence_blocks
from vector_rag.core.config import Settings
from vector_rag.core.errors import VectorError
from vector_rag.rag import evidence_context
from vector_rag.rag.citations import VectorPromptBuilder
from vector_rag.rag.clients import VectorLLMClient
from vector_rag.rag.contracts import (
    VectorAnswerRequest,
    VectorEvidence,
    VectorEvidenceLocator,
    VectorRetrievalTrace,
    VectorSearchFilters,
    VectorSearchResponse,
    VectorTokenUsage,
)
from vector_rag.rag.evidence_context import (
    EVIDENCE_TOKEN_BUDGET,
    evidence_block,
    prepare_evidence,
    token_count,
)
from vector_rag.rag.grounding import (
    GROUNDING_INSUFFICIENT_MESSAGE,
    GROUNDING_UNAVAILABLE_MESSAGE,
    resolve_grounding,
)
from vector_rag.rag.pipeline import VectorRAGService
from vector_rag.rag.sentence_evidence import sentence_scores
from vector_rag.rag.verification import classify_claim


def evidence(ref_id: str, text: str, *, parent: str | None = None) -> VectorEvidence:
    return VectorEvidence(
        ref_id=ref_id,
        chunk_id=uuid4(),
        parent_id=uuid4(),
        doc_id=uuid4(),
        source_id=uuid4(),
        source_type="file",
        version=1,
        score=0.9,
        content=text,
        parent_content=parent,
        locator=VectorEvidenceLocator(file_path="release.md", line_start=1, line_end=2),
    )


def test_prompt_manifest_keeps_hit_and_excludes_unsent_blocks():
    matched = evidence("E1", "The award was in 2020.", parent="x" * 4000 + "The award was in 2020.")
    many = [evidence(f"E{index}", "y" * 6000) for index in range(2, 12)]
    messages, shown = VectorPromptBuilder.prepare("When was the award?", [matched, *many])
    assert matched.content in shown[0].content
    assert shown[0].parent_content is None
    assert len(shown) == 11
    assert "[ref:E11]" in messages[-1]["content"]
    assert "y" * 6000 not in messages[-1]["content"]
    assert matched.content in messages[-1]["content"]


def test_repeated_parent_only_consumes_one_prompt_slot():
    first = evidence("E1", "section one", parent="section one and section two")
    second = first.model_copy(
        update={"ref_id": "E2", "content": "section two", "chunk_id": uuid4()}
    )
    third = evidence("E3", "other document")
    _, shown = VectorPromptBuilder.prepare("sections", [first, second, third])
    assert [item.ref_id for item in shown] == ["E1", "E3"]


@pytest.mark.parametrize("refs", [["E99"], '["E1"]'])
async def test_claim_format_error_is_repaired_before_publication(refs):
    usage = VectorTokenUsage(total_tokens=7)
    complete = AsyncMock(
        side_effect=[
            (json.dumps({"verdict": "SUPPORT", "evidence_refs": refs}), usage),
            ('{"verdict":"CONTRADICT","evidence_refs":["E1"]}', usage),
        ]
    )
    answer, total = await classify_claim(
        SimpleNamespace(complete=complete), "Won in 2015", [evidence("E1", "Won in 2020")]
    )
    assert answer == "CONTRADICT [ref:E1]"
    assert total.total_tokens == 14


async def test_partial_claim_requires_search_and_cannot_be_published():
    complete = AsyncMock(
        return_value=(
            '{"basis":"missing","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"award date"}',
            VectorTokenUsage(),
        )
    )
    search = AsyncMock(return_value=[])
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "SUPPORT [ref:E1]",
        [evidence("E1", "Won the prize.")],
        search=search,
        verify_claim=True,
    )
    search.assert_awaited_once_with("award date")
    assert result.text == "INSUFFICIENT"
    assert "grounding_unsupported" in result.warnings


async def test_confirmed_refusal_ends_without_rewrite():
    complete = AsyncMock(
        return_value=(
            '{"basis":"related","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"unused"}',
            VectorTokenUsage(),
        )
    )
    search = AsyncMock()
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "INSUFFICIENT",
        [evidence("E1", "Released in 2015")],
        search=search,
        verify_claim=True,
    )
    assert result.text == "INSUFFICIENT"
    complete.assert_awaited_once()
    search.assert_not_awaited()


async def test_overlooked_evidence_routes_back_to_current_context():
    usage = VectorTokenUsage(total_tokens=7)
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"direct","verdict":"CONTRADICT","sentence_ids":["E2.S1"],"search_query":""}',
                usage,
            ),
            (
                '{"verdict":"CONTRADICT","sentence_ids":["E2.S1"]}',
                usage,
            ),
        ]
    )
    search = AsyncMock()
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "INSUFFICIENT",
        [evidence("E1", "Released in 2015"), evidence("E2", "Won in 2020")],
        search=search,
        verify_claim=True,
    )
    assert result.text == "CONTRADICT [ref:E2]"
    assert result.warnings == ["grounding_repaired"]
    assert complete.await_count == 2
    retry_messages = complete.await_args.args[0]
    assert "Reconsider" in retry_messages[0]["content"]
    assert "[E2.S1] Won in 2020" in retry_messages[1]["content"]
    assert "[E1.S1] Released in 2015" in retry_messages[1]["content"]
    search.assert_not_awaited()


async def test_failed_answer_retrieves_the_missing_fact_and_checks_the_rewrite():
    released = evidence("E1", "The film was released in 2015.")
    awarded = evidence("E1", "The film won its first prize in 2020.")
    usage = VectorTokenUsage(total_tokens=10)
    complete = AsyncMock(
        side_effect=[
            ('{"supported":false,"search_query":"first film prize year"}', usage),
            ("The first prize was in 2020. [ref:E2]", usage),
            (
                '{"supported":true,"complete":true,"relations":[{"verdict":"SUPPORT","sentence_ids":["E2.S1"]}]}',
                usage,
            ),
        ]
    )
    search = AsyncMock(return_value=[released, awarded])
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "When did the film win its first prize?",
        "It won its first prize in 2015. [ref:E1]",
        [released],
        search=search,
    )
    search.assert_awaited_once_with("first film prize year")
    assert result.text == "The first prize was in 2020. [ref:E2]"
    assert result.warnings == ["grounding_repaired"]
    assert result.usage.total_tokens == 30
    review = json.loads(complete.await_args.args[0][-1]["content"])
    assert review["sources"] == {"E2": {"E2.S1": awarded.content}}
    assert result.evidences[0].chunk_id == awarded.chunk_id


@pytest.mark.parametrize("verdict", ['{"supported":true}', "not valid JSON"])
async def test_unseen_reference_and_malformed_verdict_cannot_release_a_draft(verdict):
    item = evidence("E1", "The film was released in 2015.")
    complete = AsyncMock(return_value=(verdict, VectorTokenUsage()))
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "When did the film win?",
        "2020. [ref:E99]",
        [item],
        search=None,
    )
    assert result.text == (
        GROUNDING_INSUFFICIENT_MESSAGE if verdict.startswith("{") else GROUNDING_UNAVAILABLE_MESSAGE
    )


@pytest.mark.parametrize("receipt", ["Q1", "Q99"])
async def test_mixed_repair_requires_current_receipt_and_fresh_review(receipt):
    revised = f"Fare [ref:E1]. Average [sql:{receipt}]"
    complete = AsyncMock(
        side_effect=[
            ('{"supported":false}', VectorTokenUsage()),
            (json.dumps({"answer": revised}), VectorTokenUsage()),
            (
                '{"supported":true,"relations":[{"verdict":"SUPPORT","sentence_ids":["E1.S1"]}]}',
                VectorTokenUsage(),
            ),
        ]
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Fare and average?",
        "Wrong [ref:E1] [sql:Q1]",
        [evidence("E1", "Fare.")],
        search=None,
        sql_refs=("Q1",),
        sql_previews={"Q1": "average", "Q2": "unrelated"},
    )
    assert json.loads(complete.await_args_list[1].args[0][1]["content"])["sql"] == {"Q1": "average"}
    if receipt == "Q1":
        assert complete.await_count == 3
        assert result.text == revised
        assert result.warnings == ["grounding_repaired"]
    else:
        assert result.text == GROUNDING_INSUFFICIENT_MESSAGE


async def test_supported_partial_answer_survives_an_unsuccessful_followup():
    item = evidence("E1", "The film was released in 2015.")
    draft = "The film was released in 2015 [ref:E1]. The award year is unknown."
    complete = AsyncMock(
        return_value=(
            '{"supported":true,"complete":false,"relations":[{"verdict":"SUPPORT","sentence_ids":["E1.S1"]}],"search_query":"film award year"}',
            VectorTokenUsage(),
        )
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "When was the film released and awarded?",
        draft,
        [item],
        search=AsyncMock(return_value=[]),
    )
    assert result.text == draft
    assert result.warnings == ["grounding_partial"]


async def test_rag_stream_publishes_only_the_reviewed_replacement():
    query = "When did the film win the prize?"
    item = evidence("E1", "The film was released in 2015.")
    search = VectorSearchResponse(
        query=query,
        effective_query=query,
        evidences=[item],
        trace=VectorRetrievalTrace(
            original_query=query,
            effective_query=query,
            mode="hybrid",
            candidate_count=1,
            visible_count=1,
            returned_count=1,
            rerank_applied=False,
            parent_hydrated=False,
        ),
    )
    usage = VectorTokenUsage(total_tokens=4)
    wrong_answer = "The prize was in 2015. [ref:E1]"

    async def stream(*args, **kwargs):
        yield wrong_answer, usage

    service = object.__new__(VectorRAGService)
    service._platform = SimpleNamespace(telemetry=SimpleNamespace(record_trace=AsyncMock()))
    service.search = AsyncMock(return_value=search)
    service.llm = SimpleNamespace(
        enabled=True,
        model="fake",
        stream=stream,
        complete=AsyncMock(
            side_effect=[
                ('{"supported":false}', usage),
                (wrong_answer, usage),
                ('{"supported":false}', usage),
            ]
        ),
    )
    events = [
        event async for event in service.stream_answer("alice", VectorAnswerRequest(query=query))
    ]
    assert all(wrong_answer not in event for event in events)
    final = json.loads(events[-1].split("data: ", 1)[1])
    assert final["status"] == "insufficient_evidence"
    assert final["answer"] == GROUNDING_INSUFFICIENT_MESSAGE
    assert final["citations"] == []
    assert final["usage"]["total_tokens"] == 16


async def test_agent_grounding_uses_the_tool_excerpt_and_scoped_followup():
    item = evidence("E1", "Released in 2015.", parent="Released in 2015." + "x" * 2300)
    item = prepare_evidence("When did the film win?", [item])[0]
    ledger = VectorTurnLedger(evidences=[item])
    complete = AsyncMock(
        side_effect=[
            ('{"supported":false,"search_query":"award year evidence"}', VectorTokenUsage()),
            ("Unknown", VectorTokenUsage()),
            ('{"supported":false}', VectorTokenUsage()),
        ]
    )
    search = AsyncMock(return_value=SimpleNamespace(evidences=[]))
    service = object.__new__(VectorAgentService)
    service._platform = SimpleNamespace(
        rag=SimpleNamespace(llm=SimpleNamespace(complete=complete), search=search)
    )
    requested_sources = VectorSearchFilters(source_ids=[item.source_id])
    result, _ = await service._ground_turn(
        "alice",
        "When did the film win?",
        "It won in 2015 [ref:E1].",
        ledger,
        strict_citations=True,
        turn_budget=SimpleNamespace(remaining_seconds=lambda: 5),
        filters=requested_sources,
        top_k=5,
        use_rerank=True,
    )
    payload = json.loads(complete.await_args_list[0].args[0][-1]["content"])
    presented = json.loads(format_evidence_blocks([item]).split(" ", 1)[1])
    assert (
        " ".join(payload["sources"]["E1"].values())
        == presented["before"] + presented["core"] + presented["after"]
    )
    assert len(" ".join(payload["sources"]["E1"].values())) > 1800
    search.assert_awaited_once()
    assert search.await_args.args[0] == "alice"
    assert search.await_args.args[1].filters == requested_sources
    assert result == GROUNDING_INSUFFICIENT_MESSAGE
    assert _verify_turn_citations(result, ledger, strict_citations=True)[0] == "partial"


def test_stream_distinguishes_markdown_from_a_split_citation():
    request = VectorAgentChatRequest(message="hello", stream_plain_text=True)
    stream = AnswerStream(request, VectorTurnLedger())
    assert stream.push("Read [") == "Read "
    assert stream.push("docs](url)") == "[docs](url)"
    assert stream.push(" [re") == " "
    assert stream.push("f:E1]") == ""
    assert stream.push(" more") == ""
    draft = "Read [docs](url) [ref:E1] more"
    assert stream.finish(draft, draft) == "[ref:E1] more"
    assert stream.finish(draft, GROUNDING_INSUFFICIENT_MESSAGE) == ""


def test_draft_stream_preserves_split_reference_without_duplicate_final_delta():
    request = VectorAgentChatRequest(message="hello", stream_plain_text=True, stream_draft=True)
    stream = AnswerStream(request, VectorTurnLedger())
    assert stream.push("Answer [re") == "Answer "
    assert stream.push("f:E1]") == ""
    assert stream.previewing
    assert stream.draft_piece("f:E1]") == "[ref:E1]"
    assert stream.finish("Answer [ref:E1]", "Revised") == ""


@pytest.mark.parametrize("stream_plain_text", [False, True])
async def test_agent_stream_withholds_rejected_answer(monkeypatch, stream_plain_text):
    question = "When was the award?"
    draft = "The award was in 2015. [ref:E1]"
    ledger = VectorTurnLedger(evidences=[evidence("E1", "The film was released in 2015.")])

    async def arun(*args, **kwargs):
        yield SimpleNamespace(event=RunEvent.run_content.value, content=draft, run_id="run-1")

    @asynccontextmanager
    async def session_lock(*args, **kwargs):
        yield

    @asynccontextmanager
    async def toolkits(*args, **kwargs):
        yield [], []

    monkeypatch.setattr(agent_service, "locked_session", session_lock)
    monkeypatch.setattr(agent_service, "open_mcp_toolkits", toolkits)
    service = object.__new__(VectorAgentService)
    service._platform = SimpleNamespace(
        engine=None,
        settings=SimpleNamespace(agent_turn_timeout_seconds=10, agent_max_model_calls=5),
        rag=SimpleNamespace(
            llm=SimpleNamespace(
                complete=AsyncMock(
                    side_effect=[
                        ('{"supported":false}', VectorTokenUsage()),
                        (draft, VectorTokenUsage()),
                        ('{"supported":false}', VectorTokenUsage()),
                    ]
                )
            )
        ),
    )
    service._resolve_turn_invocations = lambda request: (
        question,
        VectorResolvedInvocations(),
        "",
        None,
        None,
    )
    service._prepare_turn = AsyncMock(
        return_value=(SimpleNamespace(arun=arun), ledger, "session-1", question)
    )
    service._maybe_enqueue_memory = AsyncMock(return_value=None)
    service._save_run_display = AsyncMock()
    service._record_agent_trace = AsyncMock()

    events = [
        event
        async for event in service._stream_chat_inner(
            "alice",
            VectorAgentChatRequest(
                message=question, session_id="session-1", stream_plain_text=stream_plain_text
            ),
        )
    ]
    assert all(draft not in event for event in events)
    assert len([event for event in events if event.startswith("event: delta")]) == 1
    assert json.loads(events[-1].split("data: ", 1)[1])["answer"] == GROUNDING_INSUFFICIENT_MESSAGE
    assert service._save_run_display.await_args.kwargs["answer"] == GROUNDING_INSUFFICIENT_MESSAGE


@pytest.fixture
def model_settings():
    return Settings(
        _env_file=None,
        environment="test",
        allow_debug_header=True,
        database_url="postgresql+psycopg://test:test@localhost/vector_rag",
        qdrant_url="http://localhost:6333",
        fernet_key=Fernet.generate_key().decode(),
        embedding_base_url="https://embed.test.invalid/v1",
        embedding_api_key="fake",
        llm_base_url="https://test.invalid/v1",
        llm_api_key="fake",
        llm_model="test-model",
    )


@pytest.mark.parametrize("host", ["api.deepseek.com", "selected.test.invalid"])
async def test_flash_json_budget_is_reserved_for_verification_only(model_settings, host):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    settings = model_settings.model_copy(
        update={"llm_model": "deepseek-flash", "llm_base_url": f"https://{host}/v1"}
    )
    llm = VectorLLMClient(settings, httpx.MockTransport(respond))
    try:
        messages = [{"role": "user", "content": "Return JSON"}]
        await llm.complete(messages, json_object=True)
        await llm.complete(messages)
        if host == "api.deepseek.com":
            assert requests[0]["thinking"] == {"type": "disabled"}
        else:
            assert "thinking" not in requests[0]
        assert "thinking" not in requests[1]
    finally:
        await llm.close()


async def test_agent_grounding_keeps_the_selected_model_route(model_settings):
    def respond(request):
        assert request.url.host == "selected.test.invalid"
        assert json.loads(request.content)["model"] == "selected-model"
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

    service = object.__new__(VectorAgentService)
    service._platform = SimpleNamespace(
        settings=model_settings,
        model_transport=httpx.MockTransport(respond),
        rag=SimpleNamespace(llm=SimpleNamespace(complete=AsyncMock())),
    )
    ledger = VectorTurnLedger(evidences=[evidence("E1", "The prize was in 2020.")])
    answer = "2020. [ref:E1]"
    token = agent_service._active_user_model.set(
        ("openai", "selected-model", "https://selected.test.invalid/v1", "fake")
    )
    try:
        text, _ = await service._ground_turn(
            "alice",
            "When was the prize?",
            answer,
            ledger,
            strict_citations=True,
            turn_budget=SimpleNamespace(remaining_seconds=lambda: 5),
            filters=None,
            top_k=5,
            use_rerank=False,
        )
    finally:
        agent_service._active_user_model.reset(token)
    assert text == answer
    assert ledger.evidences[0].evidence_quotes == ["The prize was in 2020."]
    service._platform.rag.llm.complete.assert_not_called()


async def test_haystack_faithfulness_uses_shared_model_and_json_mode(model_settings):
    def respond(request):
        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "statements": [
                                        "Rome is the capital.",
                                        "Rome has 4 million inhabitants.",
                                    ],
                                    "statement_scores": [1, 0],
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = VectorLLMClient(model_settings, transport=httpx.MockTransport(respond))
    try:
        assert (
            await client.evaluate_faithfulness(
                "What is Italy's capital?", "Rome.", ["Rome is the capital of Italy."]
            )
            == 0.5
        )
    finally:
        await client.close()


async def test_claim_blind_review_preserves_exact_sentences_and_scores():
    item = evidence("E1", "首映是2015年。获奖是2020年！")
    complete = AsyncMock(
        return_value=(
            '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E1.S2"],"search_query":""}',
            VectorTokenUsage(),
        )
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "2020年获奖",
        "SUPPORT [ref:E1]",
        [item],
        search=None,
        verify_claim=True,
    )
    assert "SUPPORT [ref:E1]" not in str(complete.await_args.args[0])
    assert result.evidences[0].evidence_quotes == ["获奖是2020年！"]
    assert result.evidences[0].fact_relations[0].sentence_ids == ["E1.S2"]
    assert item.evidence_quotes == []
    assert sentence_scores(result.evidences, {item.doc_id: ["获奖是2020年！"]})["sentence_f1"] == 1
    assert sentence_scores(result.evidences, {uuid4(): ["获奖是2020年！"]})["sentence_f1"] == 0


async def test_claim_unseen_sentence_is_not_scored_as_correct_refusal():
    complete = AsyncMock(
        return_value=(
            '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E1.S9"],"search_query":""}',
            VectorTokenUsage(),
        )
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "claim",
        "SUPPORT [ref:E1]",
        [evidence("E1", "Only sentence.")],
        search=None,
        verify_claim=True,
    )
    assert result.warnings == ["grounding_unavailable"]
    assert result.text == GROUNDING_UNAVAILABLE_MESSAGE


def test_claim_depth_preserves_explicit_budgets_and_regular_answers():
    assert VectorAnswerRequest(query="claim", answer_mode="verify_claim").top_k == 10
    assert VectorAnswerRequest(query="claim", answer_mode="verify_claim", top_k=2).top_k == 2
    default = VectorAnswerRequest(query="question")
    assert (default.top_k, default.candidate_k, default.use_rerank) == (10, 50, True)
    assert not VectorAnswerRequest(query="question", use_rerank=False).use_rerank


async def test_claim_followup_preserves_both_sources_for_reconsideration():
    usage = VectorTokenUsage(total_tokens=1)
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"missing","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"prize year"}',
                usage,
            ),
            (
                '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E2.S3"],"search_query":""}',
                usage,
            ),
            (
                '{"verdict":"SUPPORT","sentence_ids":["E2.S3"]}',
                usage,
            ),
        ]
    )
    search = AsyncMock(return_value=[evidence("E1", "Outside. Film. Won in 2020. Details. Other.")])
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2020",
        "INSUFFICIENT",
        [evidence("E1", "Released in 2015.")],
        search=search,
        verify_claim=True,
    )
    assert result.text == "SUPPORT [ref:E2]"
    assert result.usage.total_tokens == 3
    window = complete.await_args.args[0][1]["content"]
    assert "Outside" in window and "Other" in window and "Released in 2015" in window
    assert "[E2.S2] Film." in window and "[E2.S3] Won in 2020." in window
    search.assert_awaited_once_with("prize year")


def test_long_claim_context_preserves_lower_ranked_evidence():
    items = [evidence(f"E{index}", "z" * 3500) for index in range(1, 11)]
    shown = prepare_evidence("claim", items)
    assert len(shown) == 10
    assert sum(token_count(evidence_block(item)) + 4 for item in shown) <= EVIDENCE_TOKEN_BUDGET
    assert shown[-1].ref_id == "E10" and shown[-1].content


async def test_independent_sentence_review_retries_bad_ids_and_drops_extra_refs():
    usage = VectorTokenUsage(total_tokens=5)
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E4.S1"],"search_query":""}',
                usage,
            ),
            (
                '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E2.S1"],"search_query":""}',
                usage,
            ),
        ]
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2020",
        "SUPPORT [ref:E1] [ref:E2]",
        [evidence("E1", "Release."), evidence("E2", "Won in 2020.")],
        search=None,
        verify_claim=True,
    )
    assert result.text == "SUPPORT [ref:E2]"
    assert result.usage.total_tokens == 10
    assert result.warnings == ["grounding_citations_revised"]


async def test_claim_search_failure_does_not_count_as_refusal():
    complete = AsyncMock(
        return_value=(
            '{"basis":"missing","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"prize year"}',
            VectorTokenUsage(),
        )
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2020",
        "INSUFFICIENT",
        [evidence("E1", "Film.")],
        search=AsyncMock(side_effect=VectorError("offline", "检索失败", 503)),
        verify_claim=True,
    )
    assert result.text == GROUNDING_UNAVAILABLE_MESSAGE
    assert "grounding_unsupported" not in result.warnings
    assert "grounding_search_unavailable" in result.warnings


@pytest.mark.parametrize("offline", [False, True])
def test_evidence_budget_preserves_late_hits_and_source_rows(monkeypatch, offline):
    if offline:
        monkeypatch.setattr(evidence_context, "_encoding", lambda: None)
    hit = "实际营业额为125亿元"
    item = evidence("E1", "历史记录" * 2300 + hit)
    item.locator.row_key = "row-2026"
    shown = prepare_evidence("营业额", [item], budget=400)
    block = evidence_block(shown[0])
    assert hit in shown[0].content and hit in shown[0].core_excerpt
    assert shown[0].content in item.content and "row-2026" in block
    assert token_count(block) + 4 <= 400
    assert prepare_evidence("营业额", [item], budget=1) == []


async def test_agent_tool_and_prompt_share_exact_visible_blocks():
    items = [evidence(f"E{i}", f"row {i}. " + "context. " * 800) for i in range(1, 11)]
    search = AsyncMock(return_value=SimpleNamespace(evidences=items, warnings=[]))
    ledger = VectorTurnLedger()
    tool = build_vector_tools(
        SimpleNamespace(rag=SimpleNamespace(search=search)), "alice", ledger, include_groups={"rag"}
    )[0]
    output = await tool("row 10")
    request = search.await_args.args[1]
    assert (request.top_k, request.candidate_k, request.use_rerank) == (10, 50, True)
    messages, shown = VectorPromptBuilder.prepare("row 10", items)
    assert output in messages[-1]["content"]
    assert ledger.evidences == shown and len(shown) == 10
    assert token_count(output) <= EVIDENCE_TOKEN_BUDGET
    assert await tool("row 10") == output
    assert len(ledger.evidences) == 10


def test_distinct_windows_keep_unique_references_after_eviction():
    ledger = VectorTurnLedger(max_items=1)
    item = evidence("E1", "First")
    assert ledger.register_evidences([item])[0].ref_id == "E1"
    for i in [2, 3]:
        current = item.model_copy(update={"content": str(i)})
        assert ledger.register_evidences([current])[0].ref_id == f"E{i}"


async def test_claim_model_receives_contiguous_source_without_ranking_hints():
    text = "First sentence. Second sentence. Third sentence."
    shown = prepare_evidence("Second sentence", [evidence("E1", text)])
    complete = AsyncMock(
        return_value=('{"verdict":"INSUFFICIENT","evidence_refs":[]}', VectorTokenUsage())
    )
    await classify_claim(SimpleNamespace(complete=complete), "Second sentence", shown)
    prompt = complete.await_args.args[0][1]["content"]
    assert prompt.endswith("[E1] " + text)


async def test_full_review_can_restore_draft_instead_of_automatic_refusal():
    usage = VectorTokenUsage(total_tokens=2)
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"direct","verdict":"SUPPORT","sentence_ids":["E1.S1"],"search_query":""}',
                usage,
            ),
            (
                '{"verdict":"CONTRADICT","sentence_ids":["E2.S1"]}',
                usage,
            ),
        ]
    )
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "CONTRADICT [ref:E2]",
        [evidence("E1", "Nominated in 2015."), evidence("E2", "Won only in 2020.")],
        search=None,
        verify_claim=True,
    )
    assert result.text == "CONTRADICT [ref:E2]"
    assert result.evidences[1].evidence_quotes == ["Won only in 2020."]
    assert result.warnings == ["grounding_confirmed"]
    assert result.usage.total_tokens == 4


async def test_conflict_without_resolution_keeps_refusal_and_never_searches():
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"conflicting","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"unused"}',
                VectorTokenUsage(),
            ),
            ('{"verdict":"INSUFFICIENT","sentence_ids":[]}', VectorTokenUsage()),
        ]
    )
    search = AsyncMock()
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "SUPPORT [ref:E1]",
        [evidence("E1", "Won in 2015."), evidence("E2", "Never won.")],
        search=search,
        verify_claim=True,
    )
    search.assert_not_awaited()
    assert result.text == "INSUFFICIENT"
    assert "grounding_unresolved" in result.warnings


async def test_reordered_claim_cannot_trigger_duplicate_search():
    complete = AsyncMock(
        return_value=(
            '{"basis":"missing","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"year Award"}',
            VectorTokenUsage(),
        )
    )
    search = AsyncMock()
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Award year?",
        "INSUFFICIENT",
        [evidence("E1", "Won a prize.")],
        search=search,
        verify_claim=True,
    )
    search.assert_not_awaited()
    assert result.text == "INSUFFICIENT"


async def test_related_only_assessment_does_not_silently_override_direct_draft():
    usage = VectorTokenUsage(total_tokens=3)
    complete = AsyncMock(
        side_effect=[
            (
                '{"basis":"related","verdict":"INSUFFICIENT","sentence_ids":[],"search_query":"unused"}',
                usage,
            ),
            (
                '{"verdict":"SUPPORT","sentence_ids":["E1.S2"]}',
                usage,
            ),
        ]
    )
    search = AsyncMock()
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "Won in 2015",
        "SUPPORT [ref:E1]",
        [evidence("E1", "First prize. Won in 2015.")],
        search=search,
        verify_claim=True,
    )
    search.assert_not_awaited()
    assert result.text == "SUPPORT [ref:E1]"
    assert result.evidences[0].evidence_quotes == ["Won in 2015."]
    assert result.usage.total_tokens == 6


async def test_repeated_citation_keeps_separate_findings():
    item = evidence("E1", "首映在2015年。获奖在2020年！票价是12.50元。")
    draft = "获奖在2020年[ref:E1]，票价12.50元[ref:E1]。"
    reply = {
        "supported": True,
        "relations": [
            {"verdict": "SUPPORT", "sentence_ids": ["E1.S2"]},
            {"verdict": "SUPPORT", "sentence_ids": ["E1.S3"]},
        ],
    }
    complete = AsyncMock(return_value=(json.dumps(reply), VectorTokenUsage()))
    result = await resolve_grounding(
        SimpleNamespace(complete=complete), "获奖年份和票价？", draft, [item], search=None
    )
    assert result.text == draft
    assert result.evidences[0].evidence_quotes == ["获奖在2020年！", "票价是12.50元。"]
    assert [relation.citation_index for relation in result.evidences[0].fact_relations] == [1, 2]
    assert not item.fact_relations
    assert complete.await_count == 1


@pytest.mark.parametrize(
    ("verdict", "ids", "expected"),
    [
        ("CONTRADICT", ["E1.S1"], GROUNDING_INSUFFICIENT_MESSAGE),
        ("INSUFFICIENT", [], GROUNDING_INSUFFICIENT_MESSAGE),
        ("SUPPORT", ["E2.S1"], GROUNDING_UNAVAILABLE_MESSAGE),
        ("SUPPORT", ["E1.S9"], GROUNDING_UNAVAILABLE_MESSAGE),
        ("SUPPORT", [], GROUNDING_UNAVAILABLE_MESSAGE),
        ("INSUFFICIENT", ["E1.S1"], GROUNDING_UNAVAILABLE_MESSAGE),
        ("SUPPORT", ["E1.S1", "E1.S1"], GROUNDING_UNAVAILABLE_MESSAGE),
        ("SUPPORT", None, GROUNDING_UNAVAILABLE_MESSAGE),
    ],
)
async def test_overall_approval_cannot_override_bad_citation(verdict, ids, expected):
    reply = {
        "supported": True,
        "relations": [] if ids is None else [{"verdict": verdict, "sentence_ids": ids}],
    }
    complete = AsyncMock(return_value=(json.dumps(reply), VectorTokenUsage()))
    result = await resolve_grounding(
        SimpleNamespace(complete=complete),
        "获奖年份？",
        "2015年[ref:E1]",
        [evidence("E1", "首次获奖是2020年。"), evidence("E2", "首映是2015年。")],
        search=None,
    )
    assert result.text == expected
    if expected == GROUNDING_INSUFFICIENT_MESSAGE:
        assert result.evidences[0].fact_relations[0].verdict == verdict
