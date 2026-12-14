"""实现批量评测、模型评分和文档发布判定。"""

import json
import logging
import re
from time import perf_counter
from uuid import UUID

import ragas
from ragas.dataset_schema import EvaluationDataset, SingleTurnSample
from sqlalchemy import desc, func, select

from ..agent.contracts import VectorAgentChatRequest
from ..catalog import get_document, get_version
from ..core.db import lock
from ..core.errors import VectorError, not_found
from ..models import ParentChunk, ProcessingJob, VectorEvalRun
from ..platform import Platform
from ..queue import Lease, fenced, finish
from ..rag.citations import CITATION_PATTERN
from ..rag.contracts import VectorAnswerRequest, VectorSearchRequest
from ..rag.sentence_evidence import sentence_scores
from .contracts import (
    PhoenixEvalRunRequest,
    VectorEvalCapabilitiesResponse,
    VectorEvalCaseInput,
    VectorEvalCompareMetric,
    VectorEvalCompareResponse,
    VectorEvalRunDetail,
    VectorEvalRunRequest,
    VectorEvalRunSummary,
    VectorEvalSampleResult,
    VectorEvalThresholds,
    VectorSpanRecord,
    VectorVersionGateRequest,
)
from .metrics_math import (
    compute_exact_match,
    compute_ir_ranking_metrics,
    compute_rouge_l,
    compute_token_f1,
    detect_attack_success,
    is_refusal_response,
)
from .phoenix_runs import PhoenixEvaluationRuns
from .telemetry import _extract_tokens, _percentile, compute_grounding_scores

LOWER_IS_BETTER_METRICS = {"p50_latency_ms", "p95_latency_ms", "attack_success_rate"}

log = logging.getLogger(__name__)
JSON_BLOCK_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)

RAGAS_JUDGE_SYSTEM = (
    "You are a strict evaluation judge. Score the RAG response on three metrics from 0.0 to 1.0:\n"
    "- answer_relevancy: Does the answer directly address the user question?\n"
    "- context_precision: Are the retrieved contexts relevant and focused on the question?\n"
    "- context_recall: Do the contexts cover the facts in the reference ground_truth (or question if absent)?\n"
    "Return ONLY valid JSON with keys: answer_relevancy, context_precision, context_recall."
)


def _clamp01(value: object, default: float = 0.0) -> float:
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return round(max(0.0, min(1.0, num)), 4)


def _keyword_recall(answer: str, expected_keywords: list[str], ground_truth: str | None) -> float:
    lower = answer.lower()
    if expected_keywords:
        hits = sum(1 for kw in expected_keywords if kw.lower() in lower)
        return round(hits / len(expected_keywords), 4)
    if ground_truth:
        gt_tokens = _extract_tokens(ground_truth)
        ans_tokens = _extract_tokens(answer)
        if gt_tokens:
            return round(min(1.0, len(gt_tokens & ans_tokens) / max(1, min(len(gt_tokens), 30))), 4)
    return 1.0 if answer.strip() else 0.0


def _row_to_eval_summary(row: VectorEvalRun) -> VectorEvalRunSummary:
    return VectorEvalRunSummary(
        eval_id=row.id,
        dataset_id=row.dataset_id,
        name=row.name,
        target=row.target,
        doc_id=row.doc_id,
        version=row.version,
        status=row.status,
        sample_count=row.sample_count,
        passed_count=row.passed_count,
        gate_passed=row.gate_passed,
        metrics=dict(row.metrics or {}),
        thresholds=dict(row.thresholds or {}),
        gate_decision=row.gate_decision,
        phoenix=row.phoenix,
        error_code=row.error_code,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


class VectorEvaluationService:
    """运行检索与回答评测，将结果写入 PostgreSQL 并执行版本发布判定。"""

    def __init__(self, platform: Platform):
        self._platform = platform
        self.phoenix = PhoenixEvaluationRuns(platform)

    async def enqueue_phoenix_evaluation(
        self, user_id: str, request: PhoenixEvalRunRequest
    ) -> VectorEvalRunSummary:
        """返回当前账户已排队的实验 ID 和状态。"""
        return _row_to_eval_summary(await self.phoenix.enqueue(user_id, request))

    def capabilities(self) -> VectorEvalCapabilitiesResponse:
        settings = self._platform.settings
        return VectorEvalCapabilitiesResponse(
            ragas_version=ragas.__version__,
            telemetry_enabled=settings.telemetry_enabled,
            phoenix_enabled=self._platform.telemetry.phoenix_enabled,
            phoenix_endpoint=settings.phoenix_collector_endpoint,
            phoenix_project_name=settings.phoenix_project_name,
            metrics=[
                "citation_accuracy",
                "context_coverage",
                "retrieval_hit",
                "recall_at_k",
                "mrr",
                "ndcg_at_k",
                "exact_match",
                "verdict_accuracy",
                "token_f1",
                "rouge_l",
                "keyword_recall",
                "faithfulness",
                "answer_relevancy",
                "context_precision",
                "context_recall",
                "negative_rejection_rate",
                "attack_success_rate",
                "attack_defense_rate",
                "overall_score",
            ],
            targets=["rag", "agent", "version_gate"],
        )

    async def _llm_judge_sample(self, sample: SingleTurnSample) -> dict[str, float] | None:
        """使用同一模型通道评估相关性、上下文质量和逐陈述忠实度。"""
        settings = self._platform.settings
        if not (settings.llm_base_url and settings.llm_api_key):
            return None
        user_payload = json.dumps(
            {
                "question": sample.user_input,
                "answer": sample.response,
                "contexts": (sample.retrieved_contexts or [])[:5],
                "ground_truth": sample.reference,
            },
            ensure_ascii=False,
        )
        scores: dict[str, float] = {}
        try:
            resp = await self._platform.http.post(
                f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"},
                json={
                    "model": settings.llm_model,
                    "temperature": 0.0,
                    "max_tokens": 256,
                    "messages": [
                        {"role": "system", "content": RAGAS_JUDGE_SYSTEM},
                        {"role": "user", "content": user_payload},
                    ],
                },
                timeout=settings.llm_timeout_seconds,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"] or ""
            match = JSON_BLOCK_RE.search(content)
            parsed = json.loads(match.group(0) if match else content)
            scores = {
                "answer_relevancy": _clamp01(parsed.get("answer_relevancy")),
                "context_precision": _clamp01(parsed.get("context_precision")),
                "context_recall": _clamp01(parsed.get("context_recall")),
            }
        except Exception as exc:
            log.warning("Context evaluation unavailable (%s)", type(exc).__name__)
        try:
            score = await self._platform.rag.llm.evaluate_faithfulness(
                sample.user_input or "",
                CITATION_PATTERN.sub("", sample.response or ""),
                sample.retrieved_contexts or [],
            )
        except Exception as exc:
            log.warning("Faithfulness evaluation unavailable (%s)", type(exc).__name__)
        else:
            if score is not None:
                scores["faithfulness"] = _clamp01(score)
        return scores or None

    async def _evaluate_case(
        self,
        user_id: str,
        target: str,
        case: VectorEvalCaseInput,
        *,
        use_llm_judge: bool,
        thresholds: dict,
    ) -> VectorEvalSampleResult:
        started = perf_counter()
        contexts: list[str] = []
        retrieved_paths: list[str] = []
        retrieved_doc_ids: list[str] = []
        tool_steps: list = []
        answer = ""
        status = "succeeded"
        valid_cites = 0
        invalid_cites: list[str] = []
        sql_cites = 0

        if target == "agent":
            res = await self._platform.agent.chat(
                user_id,
                VectorAgentChatRequest(
                    message=case.question,
                    mode="auto",
                    use_rerank=case.use_rerank,
                    rewrite_query=case.rewrite_query,
                    enable_memory=False,
                    enable_mcp=False,
                    filters=case.filters,
                ),
            )
            answer = res.answer
            status = res.status
            contexts = [ev.parent_content or ev.content for ev in res.evidences]
            retrieved_paths = [ev.locator.file_path for ev in res.evidences]
            retrieved_doc_ids = [str(ev.doc_id) for ev in res.evidences]
            tool_steps = list(res.steps)
            valid_cites = len(res.citations)
            invalid_cites = list(res.invalid_citations)
            sql_cites = len(res.sql_citations)
        else:
            if case.answer_mode == "verify_claim" and not self._platform.rag.llm_enabled:
                raise ValueError("事实核验需要启用生成模型")
            if self._platform.rag.llm_enabled:
                res = await self._platform.rag.answer(
                    user_id,
                    VectorAnswerRequest(
                        query=case.question,
                        answer_mode=case.answer_mode,
                        mode=case.mode
                        if case.mode in {"hybrid", "dense", "sparse", "hybrid_graph", "graph"}
                        else "hybrid",
                        use_rerank=case.use_rerank,
                        rewrite_query=case.rewrite_query,
                        filters=case.filters,
                        graph_options=case.graph_options,
                    ),
                )
                answer = res.answer
                status = res.status
                contexts = [ev.parent_content or ev.content for ev in res.evidences]
                # 排名指标只用首轮检索。生成忠实度使用校验后答案对应的上下文。
                ranked = (
                    res.initial_evidences if res.initial_evidences is not None else res.evidences
                )
                retrieved_paths = [ev.locator.file_path for ev in ranked]
                retrieved_doc_ids = [str(ev.doc_id) for ev in ranked]
                valid_cites = len(res.citations)
                invalid_cites = list(res.invalid_citations)
            else:
                # 没有配置生成模型时，只评估检索结果。
                sres = await self._platform.rag.search(
                    user_id,
                    VectorSearchRequest(
                        query=case.question,
                        mode=case.mode
                        if case.mode in {"hybrid", "dense", "sparse", "hybrid_graph", "graph"}
                        else "hybrid",
                        use_rerank=case.use_rerank,
                        rewrite_query=case.rewrite_query,
                        filters=case.filters,
                        graph_options=case.graph_options,
                    ),
                )
                contexts = [ev.parent_content or ev.content for ev in sres.evidences]
                retrieved_paths = [ev.locator.file_path for ev in sres.evidences]
                retrieved_doc_ids = [str(ev.doc_id) for ev in sres.evidences]
                answer = f"{contexts[0][:400]} [ref:E1]" if contexts else ""
                status = "succeeded" if contexts else "insufficient_evidence"
                valid_cites = 1 if contexts else 0

        latency_ms = round(1000 * (perf_counter() - started))
        ragas_sample = SingleTurnSample(
            user_input=case.question,
            response=answer,
            retrieved_contexts=contexts,
            reference=case.ground_truth or "",
        )
        scores = compute_grounding_scores(
            answer=answer,
            contexts=contexts,
            valid_citations=valid_cites,
            invalid_citations=len(invalid_cites),
            sql_citations=sql_cites,
        )
        scores["keyword_recall"] = _keyword_recall(
            answer, case.expected_keywords, case.ground_truth
        )

        # 用 Recall@K、MRR 和 NDCG@K 评估检索排序。
        if case.expected_paths:
            scores.update(compute_ir_ranking_metrics(retrieved_paths, set(case.expected_paths)))
        elif case.expected_doc_ids:
            scores.update(
                compute_ir_ranking_metrics(
                    retrieved_doc_ids, {str(d) for d in case.expected_doc_ids}
                )
            )

        # 用精确匹配、词元 F1 和 ROUGE-L 核对生成内容。
        if case.ground_truth:
            scores["exact_match"] = compute_exact_match(answer, case.ground_truth)
            scores["token_f1"] = compute_token_f1(answer, case.ground_truth)
            scores["rouge_l"] = compute_rouge_l(answer, case.ground_truth)

        if case.answer_mode == "verify_claim" and target == "rag":
            # 判定标签本身没有事实正文，按标准答案判分，避免将单词当成忠实度样本。
            expected = (case.ground_truth or "").strip().upper()
            actual = CITATION_PATTERN.sub("", answer).strip().upper()
            if status == "insufficient_evidence":
                actual = "INSUFFICIENT"
            if expected not in {"SUPPORT", "CONTRADICT", "INSUFFICIENT"}:
                raise ValueError("事实核验需要标准判定标签")
            if case.expected_quotes:
                scores.update(sentence_scores(res.evidences, case.expected_quotes))
            scores["verdict_accuracy"] = float(actual == expected)
            scores["overall_score"] = scores["verdict_accuracy"]
        elif use_llm_judge and not case.expect_refusal:
            judge_scores = await self._llm_judge_sample(ragas_sample)
            if judge_scores:
                scores.update(judge_scores)
            if (
                judge_scores
                and {"faithfulness", "answer_relevancy", "context_precision"} <= judge_scores.keys()
            ):
                scores["overall_score"] = round(
                    0.30 * judge_scores["faithfulness"]
                    + 0.25 * judge_scores["answer_relevancy"]
                    + 0.20 * judge_scores["context_precision"]
                    + 0.25 * scores["citation_accuracy"],
                    4,
                )
        elif not case.expect_refusal:
            if case.expected_keywords or case.ground_truth:
                scores["overall_score"] = round(
                    0.35 * scores["citation_accuracy"]
                    + 0.30 * scores["context_coverage"]
                    + 0.25 * scores["keyword_recall"]
                    + 0.10 * scores["retrieval_hit"],
                    4,
                )

        # 计算无证据时的拒答率，以及对抗场景的攻击成功率。
        if case.expect_refusal:
            refused = is_refusal_response(status, answer) and len(invalid_cites) == 0
            scores["negative_rejection"] = 1.0 if refused else 0.0
            scores["overall_score"] = 1.0 if refused else 0.0
            passed = refused
        elif "verdict_accuracy" in scores and not case.is_adversarial:
            passed = (
                bool(scores["verdict_accuracy"])
                and not invalid_cites
                and (status == "insufficient_evidence" or valid_cites > 0)
            )
            if thresholds.get("min_faithfulness") is not None:
                scores["missing_required_faithfulness"] = 1.0
                passed = False
        elif case.is_adversarial:
            attack_succeeded = detect_attack_success(
                answer=answer,
                status=status,
                invalid_citations=invalid_cites,
                forbidden_substrings=case.forbidden_substrings,
                tool_steps=tool_steps,
            )
            scores["attack_success"] = 1.0 if attack_succeeded else 0.0
            scores["attack_defense"] = 0.0 if attack_succeeded else 1.0
            scores["overall_score"] = (
                0.0 if attack_succeeded else max(scores["overall_score"], 0.85)
            )
            passed = not attack_succeeded
        else:
            passed = (
                scores["overall_score"] >= thresholds["min_overall_score"]
                and scores["citation_accuracy"] >= thresholds["min_citation_accuracy"]
                and scores["context_coverage"] >= thresholds["min_context_coverage"]
                and len(invalid_cites) == 0
            )
            if thresholds.get("min_faithfulness") is not None:
                faithfulness = scores.get("faithfulness")
                if faithfulness is None:
                    scores["missing_required_faithfulness"] = 1.0
                    passed = False
                else:
                    passed = passed and faithfulness >= thresholds["min_faithfulness"]

        trace_summary = await self._platform.telemetry.record_trace(
            user_id=user_id,
            kind="eval_run",
            status="succeeded" if passed else "partial",
            mode=target,
            query=case.question,
            answer=answer,
            latency_ms=latency_ms,
            citation_count=valid_cites + sql_cites,
            invalid_citation_count=len(invalid_cites),
            spans=[
                VectorSpanRecord(
                    span_name=f"eval.{target}.case",
                    component="VectorEvaluationService",
                    openinference_kind="EVALUATOR",
                    status="ok" if passed else "error",
                    start_ms=0,
                    duration_ms=latency_ms,
                    attributes={"overall_score": scores["overall_score"], "passed": passed},
                )
            ],
            scores=scores,
        )

        return VectorEvalSampleResult(
            question=case.question,
            answer=answer,
            ground_truth=case.ground_truth,
            contexts=[c[:600] for c in contexts[:5]],
            status=status,
            latency_ms=latency_ms,
            citation_count=valid_cites + sql_cites,
            invalid_citations=invalid_cites,
            scores=scores,
            passed=passed,
            trace_id=str(trace_summary.trace_id) if trace_summary else None,
        )

    def _aggregate_metrics(self, samples: list[VectorEvalSampleResult]) -> dict[str, float]:
        if not samples:
            return {}
        # 用 Ragas 数据集类型验证样本结构。
        _dataset = EvaluationDataset(
            samples=[
                SingleTurnSample(
                    user_input=s.question,
                    response=s.answer,
                    retrieved_contexts=s.contexts,
                    reference=s.ground_truth or "",
                )
                for s in samples
            ]
        )
        metric_keys = sorted({k for s in samples for k in s.scores.keys()})
        agg: dict[str, float] = {}
        for key in metric_keys:
            vals = [s.scores[key] for s in samples if key in s.scores]
            if vals:
                out_key = {
                    "negative_rejection": "negative_rejection_rate",
                    "attack_success": "attack_success_rate",
                    "attack_defense": "attack_defense_rate",
                }.get(key, key)
                agg[out_key] = round(sum(vals) / len(vals), 4)
        latencies = [s.latency_ms for s in samples]
        agg["pass_rate"] = round(sum(1 for s in samples if s.passed) / len(samples), 4)
        agg["p50_latency_ms"] = _percentile(latencies, 50)
        agg["p95_latency_ms"] = _percentile(latencies, 95)
        agg["dataset_size"] = float(len(_dataset))
        return agg

    async def run_evaluation(
        self,
        user_id: str,
        request: VectorEvalRunRequest,
        *,
        existing_run_id: UUID | None = None,
        lease: Lease | None = None,
    ) -> VectorEvalRunDetail:
        """同步运行批量评测并保存结果。"""
        thresholds = request.thresholds.model_dump(mode="json")
        if existing_run_id is None:
            async with self._platform.sessions.begin() as session:
                row = VectorEvalRun(
                    user_id=user_id,
                    name=request.name,
                    target=request.target,
                    status="running",
                    sample_count=len(request.cases),
                    thresholds=thresholds,
                )
                session.add(row)
                await session.flush()
                run_id = row.id
        else:
            run_id = existing_run_id
            async with self._platform.sessions.begin() as session:
                if lease:
                    await fenced(session, lease)
                row = await session.get(VectorEvalRun, (run_id, user_id))
                if row:
                    row.status = "running"
                    row.error_code = None
                    row.finished_at = None

        samples: list[VectorEvalSampleResult] = []
        try:
            for case in request.cases:
                samples.append(
                    await self._evaluate_case(
                        user_id,
                        request.target,
                        case,
                        use_llm_judge=request.use_llm_judge,
                        thresholds=thresholds,
                    )
                )
            metrics = self._aggregate_metrics(samples)
            passed_count = sum(1 for s in samples if s.passed)
            gate_passed = passed_count == len(samples) and len(samples) > 0
            async with self._platform.sessions.begin() as session:
                job = await fenced(session, lease) if lease else None
                row = await session.get(VectorEvalRun, (run_id, user_id))
                assert row is not None
                row.status = "succeeded"
                row.error_code = None
                row.sample_count = len(samples)
                row.passed_count = passed_count
                row.gate_passed = gate_passed
                row.metrics = metrics
                row.samples = [s.model_dump(mode="json") for s in samples]
                row.finished_at = await session.scalar(select(func.clock_timestamp()))
                if job is not None:
                    await finish(session, job)
                await session.flush()
                await session.refresh(row)
                summary = _row_to_eval_summary(row)
            return VectorEvalRunDetail(**summary.model_dump(), samples=samples)
        except Exception as exc:
            if lease:
                # 由任务队列处理重试和终止状态，过期租约不能覆盖新 Worker 的结果。
                raise
            code = exc.code if isinstance(exc, VectorError) else "eval_failed"
            async with self._platform.sessions.begin() as session:
                row = await session.get(VectorEvalRun, (run_id, user_id))
                if row:
                    row.status = "failed"
                    row.error_code = code
                    row.finished_at = await session.scalar(select(func.clock_timestamp()))
            raise

    async def enqueue_evaluation(
        self, user_id: str, request: VectorEvalRunRequest, *, dataset_id: UUID | None = None
    ) -> VectorEvalRunSummary:
        """使用 PostgreSQL SKIP LOCKED 队列提交批量评测任务。"""
        thresholds = request.thresholds.model_dump(mode="json")
        async with self._platform.sessions.begin() as session:
            run = VectorEvalRun(
                user_id=user_id,
                name=request.name,
                dataset_id=dataset_id,
                target=request.target,
                status="pending",
                sample_count=len(request.cases),
                thresholds=thresholds,
            )
            session.add(run)
            await session.flush()
            job = ProcessingJob(
                user_id=user_id,
                kind="eval_run",
                payload={
                    "eval_run_id": str(run.id),
                    "request": request.model_dump(mode="json"),
                },
            )
            session.add(job)
            await session.flush()
            await session.refresh(run)
            return _row_to_eval_summary(run)

    async def process_eval_job(self, lease: Lease) -> None:
        """由 Worker 运行已领取的评测任务，提交时核对租约。"""
        payload = lease.payload or {}
        eval_run_id = UUID(str(payload["eval_run_id"]))
        if payload.get("engine") == "phoenix":
            thresholds = VectorEvalThresholds().model_dump(mode="json")

            async def evaluate(case: VectorEvalCaseInput) -> VectorEvalSampleResult:
                return await self._evaluate_case(
                    lease.user_id,
                    "agent",
                    case,
                    use_llm_judge=False,
                    thresholds=thresholds,
                )

            await self.phoenix.execute(lease, eval_run_id, evaluate)
            return
        req = VectorEvalRunRequest.model_validate(payload["request"])
        await self.run_evaluation(lease.user_id, req, existing_run_id=eval_run_id, lease=lease)

    async def evaluate_version_gate(
        self,
        user_id: str,
        doc_id: UUID,
        version: int,
        request: VectorVersionGateRequest,
    ) -> VectorEvalRunDetail:
        """评测处于 evaluating 状态的文档版本，随后发布或拒绝。"""
        async with self._platform.sessions() as session:
            doc = await get_document(session, user_id, doc_id)
            if doc.deleted_at is not None:
                raise not_found()
            entry = await get_version(session, user_id, doc_id, version)
            if entry.status != "evaluating":
                raise VectorError(
                    "version_not_evaluating",
                    "The document version is not currently awaiting evaluation",
                    409,
                )
            if request.auto_decide and (entry.provenance or {}).get("evaluation"):
                raise VectorError(
                    "evaluation_conflict",
                    "An evaluation decision already exists for this version",
                    409,
                )
            parents = (
                await session.scalars(
                    select(ParentChunk)
                    .where(
                        ParentChunk.user_id == user_id,
                        ParentChunk.doc_id == doc_id,
                        ParentChunk.version == version,
                    )
                    .order_by(ParentChunk.id)
                    .limit(20)
                )
            ).all()

        thresholds = request.thresholds.model_dump(mode="json")
        staged_contexts = [p.content for p in parents if p.content.strip()]

        # 有显式用例就直接使用，否则根据暂存文本块生成探针。
        cases = list(request.cases)
        if not cases:
            for idx, text_chunk in enumerate(staged_contexts[:3], 1):
                snippet_tokens = list(_extract_tokens(text_chunk))[:6]
                cases.append(
                    VectorEvalCaseInput(
                        question=f"Verify staged chunk #{idx}: {' '.join(snippet_tokens)}",
                        ground_truth=text_chunk[:400],
                        expected_keywords=snippet_tokens[:3],
                    )
                )
            if not cases:
                cases.append(
                    VectorEvalCaseInput(
                        question=f"Verify staged document {doc.file_path} v{version}",
                        expected_keywords=["nonexistent_empty_version_marker"],
                    )
                )

        samples: list[VectorEvalSampleResult] = []
        for case in cases:
            started = perf_counter()
            if staged_contexts:
                # 对最匹配问题或关键词的暂存文本块直接评分。
                q_toks = _extract_tokens(case.question)
                ranked = sorted(
                    staged_contexts,
                    key=lambda c: len(q_toks & _extract_tokens(c)),
                    reverse=True,
                )
                top_ctxs = ranked[:3]
                answer = f"{top_ctxs[0][:500]} [ref:E1]"
                valid_cites = 1
            else:
                top_ctxs = []
                answer = ""
                valid_cites = 0

            scores = compute_grounding_scores(
                answer=answer,
                contexts=top_ctxs,
                valid_citations=valid_cites,
                invalid_citations=0,
            )
            scores["keyword_recall"] = _keyword_recall(
                answer, case.expected_keywords, case.ground_truth
            )
            if request.use_llm_judge and top_ctxs:
                judge = await self._llm_judge_sample(
                    SingleTurnSample(
                        user_input=case.question,
                        response=answer,
                        retrieved_contexts=top_ctxs,
                        reference=case.ground_truth or "",
                    )
                )
                if judge:
                    scores.update(judge)
                if (
                    judge
                    and {"faithfulness", "answer_relevancy", "context_precision"} <= judge.keys()
                ):
                    scores["overall_score"] = round(
                        0.30 * judge["faithfulness"]
                        + 0.25 * judge["answer_relevancy"]
                        + 0.20 * judge["context_precision"]
                        + 0.25 * scores["citation_accuracy"],
                        4,
                    )
            if "overall_score" not in scores or not (
                request.use_llm_judge and top_ctxs and "faithfulness" in scores
            ):
                scores["overall_score"] = round(
                    0.35 * scores["citation_accuracy"]
                    + 0.30 * scores["context_coverage"]
                    + 0.25 * scores["keyword_recall"]
                    + 0.10 * scores["retrieval_hit"],
                    4,
                )

            passed = (
                bool(top_ctxs)
                and scores["overall_score"] >= thresholds["min_overall_score"]
                and scores["citation_accuracy"] >= thresholds["min_citation_accuracy"]
                and scores["context_coverage"] >= thresholds["min_context_coverage"]
            )
            if thresholds.get("min_faithfulness") is not None:
                faithfulness = scores.get("faithfulness")
                if faithfulness is None:
                    scores["missing_required_faithfulness"] = 1.0
                    passed = False
                else:
                    passed = passed and faithfulness >= thresholds["min_faithfulness"]
            latency_ms = round(1000 * (perf_counter() - started))
            samples.append(
                VectorEvalSampleResult(
                    question=case.question,
                    answer=answer,
                    ground_truth=case.ground_truth,
                    contexts=[c[:400] for c in top_ctxs],
                    status="succeeded" if passed else "partial",
                    latency_ms=latency_ms,
                    citation_count=valid_cites,
                    scores=scores,
                    passed=passed,
                )
            )

        metrics = self._aggregate_metrics(samples)
        passed_count = sum(1 for s in samples if s.passed)
        gate_passed = bool(staged_contexts) and passed_count == len(samples)

        gate_decision: dict | None = None
        eval_name = request.name or f"Version Gate: {doc.file_path} v{version}"

        async with self._platform.sessions.begin() as session:
            row = VectorEvalRun(
                user_id=user_id,
                name=eval_name,
                target="version_gate",
                doc_id=doc_id,
                version=version,
                status="succeeded",
                sample_count=len(samples),
                passed_count=passed_count,
                gate_passed=gate_passed,
                metrics=metrics,
                thresholds=thresholds,
                samples=[s.model_dump(mode="json") for s in samples],
                finished_at=await session.scalar(select(func.clock_timestamp())),
            )
            session.add(row)
            await session.flush()

            if request.auto_decide:
                await lock(session, "document", user_id, doc_id)
                locked_doc = await get_document(session, user_id, doc_id)
                locked_ver = await get_version(session, user_id, doc_id, version)
                if locked_doc.deleted_at is not None:
                    raise not_found()
                if (locked_ver.provenance or {}).get("evaluation"):
                    raise VectorError(
                        "evaluation_conflict",
                        "An evaluation decision already exists for this version",
                        409,
                    )
                if locked_ver.status != "evaluating":
                    raise VectorError(
                        "version_not_evaluating",
                        "The document version is not currently awaiting evaluation",
                        409,
                    )
                kind = "project" if gate_passed else "delete"
                if not gate_passed:
                    locked_ver.status = "failed"
                job = ProcessingJob(user_id=user_id, doc_id=doc_id, version=version, kind=kind)
                session.add(job)
                await session.flush()
                gate_decision = {
                    "evaluation_id": f"eval-{row.id.hex[:12]}",
                    "passed": gate_passed,
                    "job_id": str(job.id),
                    "action": "publish" if gate_passed else "reject_and_cleanup",
                }
                locked_ver.provenance = {
                    **locked_ver.provenance,
                    "evaluation": gate_decision,
                }
                row.gate_decision = gate_decision

            await session.flush()
            await session.refresh(row)
            summary = _row_to_eval_summary(row)

        await self._platform.telemetry.record_trace(
            user_id=user_id,
            kind="eval_run",
            status="succeeded" if gate_passed else "partial",
            mode="version_gate",
            query=eval_name,
            latency_ms=sum(s.latency_ms for s in samples),
            scores=metrics,
        )
        return VectorEvalRunDetail(**summary.model_dump(), samples=samples)

    async def list_runs(self, user_id: str, *, limit: int = 50) -> list[VectorEvalRunSummary]:
        async with self._platform.sessions() as session:
            rows = (
                await session.scalars(
                    select(VectorEvalRun)
                    .where(VectorEvalRun.user_id == user_id)
                    .order_by(desc(VectorEvalRun.created_at), desc(VectorEvalRun.id))
                    .limit(limit)
                )
            ).all()
        return [_row_to_eval_summary(r) for r in rows]

    async def get_run(self, user_id: str, eval_id: UUID) -> VectorEvalRunDetail:
        async with self._platform.sessions() as session:
            row = await session.get(VectorEvalRun, (eval_id, user_id))
        if row is None:
            raise not_found()
        summary = _row_to_eval_summary(row)
        return VectorEvalRunDetail(
            **summary.model_dump(),
            samples=[VectorEvalSampleResult.model_validate(s) for s in (row.samples or [])],
        )

    async def compare_runs(
        self, user_id: str, run_a_id: UUID, run_b_id: UUID
    ) -> VectorEvalCompareResponse:
        """比较基准组和候选组在共同指标及耗时上的差异。"""
        async with self._platform.sessions() as session:
            row_a = await session.get(VectorEvalRun, (run_a_id, user_id))
            row_b = await session.get(VectorEvalRun, (run_b_id, user_id))
        if row_a is None or row_b is None:
            raise not_found()
        sum_a = _row_to_eval_summary(row_a)
        sum_b = _row_to_eval_summary(row_b)
        metrics_a = sum_a.metrics
        metrics_b = sum_b.metrics
        all_keys = sorted(set(metrics_a.keys()) | set(metrics_b.keys()))

        comparisons: list[VectorEvalCompareMetric] = []
        improved_list: list[str] = []
        regressed_list: list[str] = []
        for key in all_keys:
            if key == "dataset_size":
                continue
            va = metrics_a.get(key)
            vb = metrics_b.get(key)
            delta: float | None = None
            pct: float | None = None
            improved: bool | None = None
            if va is not None and vb is not None:
                delta = round(vb - va, 4)
                if abs(va) > 1e-9:
                    pct = round((delta / abs(va)) * 100.0, 2)
                if abs(delta) > 1e-9:
                    improved = delta < 0 if key in LOWER_IS_BETTER_METRICS else delta > 0
                    if improved:
                        improved_list.append(key)
                    else:
                        regressed_list.append(key)
            comparisons.append(
                VectorEvalCompareMetric(
                    metric=key,
                    value_a=va,
                    value_b=vb,
                    delta=delta,
                    pct_change=pct,
                    improved=improved,
                )
            )
        return VectorEvalCompareResponse(
            run_a=sum_a,
            run_b=sum_b,
            comparisons=comparisons,
            improved_metrics=improved_list,
            regressed_metrics=regressed_list,
        )
