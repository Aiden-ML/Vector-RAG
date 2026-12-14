"""用可控分类结果覆盖发布边界，真实权重的数值对照独立执行。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from vector_rag.agent.service import VectorAgentService
from vector_rag.agent.tools import VectorTurnLedger, build_vector_tools
from vector_rag.core.errors import VectorError
from vector_rag.rag.contracts import (
    VectorAnswerRequest,
    VectorEvidence,
    VectorEvidenceLocator,
    VectorRetrievalTrace,
    VectorSearchResponse,
    VectorTokenUsage,
)
from vector_rag.rag.facts import answer_from_facts, verify_fact
from vector_rag.rag.grounding import GROUNDING_INSUFFICIENT_MESSAGE
from vector_rag.rag.pipeline import VectorRAGService

SUPPORT = ([0.01, 0.01, 0.98], [0.2, 0.99])
OPPOSITE = ([0.98, 0.01, 0.01], [0.1, 0.9])
MISSING = ([0.01, 0.98, 0.01], [0.1, 0.1])
CLAIM = VectorAnswerRequest(query="首次获奖是2015年", answer_mode="verify_claim")


def item(index=1):
    return VectorEvidence(
        ref_id=f"E{index}",
        chunk_id=uuid4(),
        parent_id=uuid4(),
        doc_id=uuid4(),
        source_id=uuid4(),
        source_type="file",
        version=1,
        score=0.9,
        content="影片于2015年首映。首次获奖是2020年。",
        parent_content="不应进入最终提示的父文档",
        locator=VectorEvidenceLocator(file_path="film.md", heading="获奖记录"),
    )


def classifier(*rows):
    return SimpleNamespace(predict=AsyncMock(return_value=rows))


def client(*answers):
    return SimpleNamespace(
        enabled=True,
        model="test",
        complete=AsyncMock(
            side_effect=[(text, VectorTokenUsage(total_tokens=7)) for text in answers]
        ),
    )


@pytest.mark.parametrize(
    ("predictions", "reason"),
    [
        ([MISSING], "fact_insufficient"),
        ([SUPPORT, OPPOSITE], "fact_conflict"),
        ([([0.99, 0.01, 0], [0.02, 0.03])], "fact_missing_quotes"),
    ],
)
async def test_no_decisive_evidence_blocks_generation(predictions, reason):
    llm = client()
    answer, shown, _, warnings = await answer_from_facts(
        llm, classifier(*predictions), CLAIM, [item(i + 1) for i in range(len(predictions))]
    )
    assert answer == "INSUFFICIENT" and not shown and reason in warnings
    llm.complete.assert_not_awaited()


async def test_model_receives_full_top_ten_only_and_preserves_ref():
    model = classifier(*([MISSING] * 8 + [([0.8, 0.1, 0.1], [0.9, 0.1]), OPPOSITE]))
    llm = client('{"verdict":"CONTRADICT","evidence_refs":["E10"]}')
    items = [item(i + 1) for i in range(11)]
    text, shown, usage, warnings = await answer_from_facts(llm, model, CLAIM, items)
    assert (
        model.predict.await_args.args[1]
        == [("获奖记录", ["影片于2015年首映。", "首次获奖是2020年。"])] * 10
    )
    assert text == "CONTRADICT [ref:E10]" and not warnings
    assert usage.total_tokens == 7 and shown[0].claim_verdict == "CONTRADICT"
    assert shown[0].evidence_quotes == ["首次获奖是2020年。"] and shown[0].parent_content is None
    prompt = llm.complete.await_args.args[0][-1]["content"]
    assert "首次获奖是2020年。" in prompt and "首映" not in prompt and "父文档" not in prompt
    assert items[-2].evidence_quotes == []


async def test_disagreement_with_generator_abstains():
    llm = client('{"verdict":"SUPPORT","evidence_refs":["E1"]}')
    answer, shown, _, warnings = await answer_from_facts(llm, classifier(OPPOSITE), CLAIM, [item()])
    assert answer == "INSUFFICIENT" and not shown and "fact_disagreement" in warnings


async def test_open_question_outputs_only_selected_original():
    llm = client('{"claims":["首次获奖是2020年"]}', '{"refs":["E1"]}')
    model = classifier(SUPPORT)
    answer, _, usage, _ = await answer_from_facts(
        llm, model, VectorAnswerRequest(query="何时首次获奖？"), [item()]
    )
    assert model.predict.await_args.args[0] == "首次获奖是2020年"
    assert answer == "首次获奖是2020年。 [ref:E1]" and usage.total_tokens == 14


async def test_open_question_rejects_fabricated_source():
    llm = client('{"claims":["首次获奖是2020年"]}', '{"refs":["E9"]}')
    with pytest.raises(VectorError) as caught:
        await answer_from_facts(
            llm, classifier(SUPPORT), VectorAnswerRequest(query="何时获奖"), [item()]
        )
    assert caught.value.code == "fact_selection_invalid"


async def test_agent_cannot_publish_when_tool_has_no_verified_evidence():
    rag = SimpleNamespace(
        fact_model=classifier(MISSING),
        llm=client('{"claims":["首次获奖是2015年"]}'),
        search=AsyncMock(return_value=SimpleNamespace(evidences=[item()], warnings=[])),
    )
    service = object.__new__(VectorAgentService)
    service._platform = SimpleNamespace(rag=rag)
    ledger = VectorTurnLedger()
    tool = build_vector_tools(service._platform, "alice", ledger, include_groups={"rag"})[0]
    assert "INSUFFICIENT" in await tool("何时首次获奖")
    text, usage = await service._ground_turn(
        "alice",
        "何时首次获奖",
        "2015年 [ref:E1]",
        ledger,
        strict_citations=False,
        turn_budget=None,
        filters=None,
        top_k=10,
        use_rerank=True,
    )
    assert (
        text == GROUNDING_INSUFFICIENT_MESSAGE and not ledger.evidences and usage.total_tokens == 7
    )


async def test_stream_blocks_unsupported_before_first_delta():
    service = object.__new__(VectorRAGService)
    service._platform = SimpleNamespace(telemetry=SimpleNamespace(record_trace=AsyncMock()))
    service.llm = client()
    service.fact_model = classifier(MISSING)
    service.search = AsyncMock(
        return_value=VectorSearchResponse(
            query=CLAIM.query,
            effective_query=CLAIM.query,
            evidences=[item()],
            trace=VectorRetrievalTrace(
                original_query=CLAIM.query,
                effective_query=CLAIM.query,
                mode="hybrid",
                candidate_count=1,
                visible_count=1,
                returned_count=1,
                rerank_applied=True,
                parent_hydrated=False,
            ),
        )
    )
    events = [event async for event in service.stream_answer("alice", CLAIM)]
    assert "INSUFFICIENT" in events[-1] and all("首映" not in event for event in events)
    service.llm.complete.assert_not_awaited()


async def test_model_failure_is_not_an_abstention():
    model = classifier()
    model.predict.side_effect = VectorError("fact_model_unavailable", "不可用", 503)
    with pytest.raises(VectorError) as caught:
        await verify_fact(model, CLAIM.query, [item()])
    assert caught.value.code == "fact_model_unavailable"


async def test_parent_evidence_is_verified_once():
    """两个子块共享父段时核验完整父段，最终只发布判定选中的句子。"""
    first = item()
    text = first.content
    first.parent_content = text
    first.content = "影片于2015年首映。"
    second = first.model_copy(update={"content": "首次获奖是2020年。", "ref_id": "E2"})
    model = classifier(OPPOSITE)
    result = await verify_fact(model, CLAIM.query, [first, second])
    model.predict.assert_awaited_once_with(
        CLAIM.query, [("获奖记录", [first.content, second.content])]
    )
    assert result.evidence.content == second.content
    assert result.evidence.parent_content is None
