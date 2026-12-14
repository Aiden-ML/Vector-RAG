"""编排 Vector RAG 的检索、问答和 SSE 流式响应。"""

import json
from collections.abc import AsyncIterator
from time import perf_counter
from uuid import UUID

from haystack import AsyncPipeline
from haystack import Document as VectorPipelineDocument

from ..core.embeddings import DENSE_DIMENSIONS
from ..core.errors import VectorError
from ..platform import Platform
from .citations import VectorCitationVerifier, VectorPromptBuilder
from .clients import RerankOverride, VectorLLMClient, VectorRerankClient, use_rerank_override
from .components import (
    VectorQdrantHybridRetriever,
    VectorQueryRewriter,
    VectorReranker,
    VectorVisibilityHydrator,
)
from .contracts import (
    VectorAnswerRequest,
    VectorAnswerResponse,
    VectorCapabilitiesResponse,
    VectorEvidence,
    VectorEvidenceLocator,
    VectorRetrievalTrace,
    VectorSearchRequest,
    VectorSearchResponse,
    VectorTokenUsage,
    add_usage,
)
from .evidence_context import prepare_evidence
from .fact_model import FactModel
from .facts import answer_from_facts
from .grounding import resolve_grounding
from .verification import classify_claim

INSUFFICIENT_EVIDENCE_MESSAGE = (
    "No verified Vector knowledge-base evidence matched this query. "
    "Try broadening your search terms or uploading relevant documents first."
)


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


class VectorRAGService:
    """Vector 检索与问答服务。"""

    fact_model: FactModel | None = None

    def __init__(self, platform: Platform):
        self._platform = platform
        self.llm = VectorLLMClient(platform.settings, platform.model_transport)
        self.reranker = VectorRerankClient(platform.settings, platform.http)
        settings = platform.settings
        self.fact_model = (
            FactModel(settings.fact_model_path, settings.fact_model_device)
            if settings.fact_model_path
            else None
        )
        self._pipeline = self._build_pipeline()

    @property
    def llm_enabled(self) -> bool:
        return self.llm.enabled

    def _build_pipeline(self) -> AsyncPipeline:
        pipeline = AsyncPipeline()
        pipeline.add_component("rewriter", VectorQueryRewriter(self.llm))
        pipeline.add_component(
            "retriever", VectorQdrantHybridRetriever(self._platform, self.reranker)
        )
        pipeline.add_component("hydrator", VectorVisibilityHydrator(self._platform))
        pipeline.add_component("reranker", VectorReranker(self.reranker))

        pipeline.connect("rewriter.effective_query", "retriever.query")
        pipeline.connect("retriever.documents", "hydrator.documents")
        pipeline.connect("rewriter.effective_query", "reranker.query")
        pipeline.connect("hydrator.documents", "reranker.documents")
        return pipeline

    def capabilities(self) -> VectorCapabilitiesResponse:
        """描述当前启用的检索和生成能力，省略凭据。"""
        settings = self._platform.settings
        return VectorCapabilitiesResponse(
            collection=self._platform.vectors.collection,
            embedding_model="BAAI/bge-m3"
            if settings.bge_m3_model_path
            else settings.embedding_model,
            dense_dimensions=DENSE_DIMENSIONS,
            retrieval_modes=["hybrid", "dense", "sparse", "hybrid_graph", "graph"],
            rerank_enabled=self.reranker.enabled,
            rerank_model=self.reranker.model,
            fact_verifier_enabled=self.fact_model is not None,
            llm_enabled=self.llm.enabled,
            llm_model=self.llm.model,
            pipeline_components=list(self._pipeline.graph.nodes),
        )

    @staticmethod
    def _to_evidences(documents: list[VectorPipelineDocument]) -> list[VectorEvidence]:
        evidences: list[VectorEvidence] = []
        for index, doc in enumerate(documents, 1):
            meta = doc.meta
            locator_raw = meta.get("locator") or {}
            parent_loc_raw = meta.get("parent_locator")
            evidences.append(
                VectorEvidence(
                    ref_id=f"E{index}",
                    chunk_id=UUID(str(meta["chunk_id"])),
                    parent_id=UUID(str(meta["parent_id"])),
                    doc_id=UUID(str(meta["doc_id"])),
                    source_id=UUID(str(meta["source_id"])),
                    source_type=meta["source_type"],
                    version=int(meta["version"]),
                    score=float(doc.score or 0.0),
                    rerank_score=(
                        float(meta["rerank_score"])
                        if meta.get("rerank_score") is not None
                        else None
                    ),
                    content=doc.content or "",
                    parent_content=meta.get("parent_content"),
                    locator=VectorEvidenceLocator.model_validate(locator_raw),
                    parent_locator=(
                        VectorEvidenceLocator.model_validate(parent_loc_raw)
                        if isinstance(parent_loc_raw, dict)
                        else None
                    ),
                    graph_path=meta.get("graph_path", []),
                )
            )
        return evidences

    @staticmethod
    def _unwrap_vector_error(exc: BaseException) -> VectorError | None:
        seen: set[int] = set()
        current: BaseException | None = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if isinstance(current, VectorError):
                return current
            current = current.__cause__ or current.__context__
        return None

    async def _load_user_rerank_override(self, user_id: str) -> RerankOverride | None:
        from sqlalchemy import select

        from ..models import UserModel

        try:
            async with self._platform.sessions() as session:
                item = await session.scalar(
                    select(UserModel).where(
                        UserModel.user_id == user_id, UserModel.provider_id.startswith("rerank:")
                    )
                )
                if item is None:
                    return None
                raw_key = (
                    self._platform.cipher.decrypt(item.encrypted_api_key)
                    .get_secret_value()
                    .strip()
                    if item.encrypted_api_key
                    else ""
                )
                extra = item.extra or {}
                return RerankOverride(
                    base_url=item.base_url,
                    api_key=raw_key,
                    model=item.model_id,
                    protocol=str(extra.get("rerank_protocol", "auto")),
                )
        except Exception:
            return None

    async def search(
        self, user_id: str, request: VectorSearchRequest, *, _emit_trace: bool = True
    ) -> VectorSearchResponse:
        """只在已认证账户有权访问的范围内运行检索。"""
        started = perf_counter()
        rerank_override = (
            await self._load_user_rerank_override(user_id) if request.use_rerank else None
        )
        try:
            with use_rerank_override(rerank_override):
                outputs = await self._pipeline.run_async(
                    data={
                        "rewriter": {
                            "query": request.query.strip(),
                            "rewrite_query": request.rewrite_query,
                        },
                        "retriever": {
                            "user_id": user_id,
                            "mode": request.mode,
                            "candidate_k": request.candidate_k,
                            "hybrid_prefetch_k": request.hybrid_prefetch_k,
                            "filters": request.filters,
                            "graph_query": request.query,
                            "graph_options": request.graph_options,
                            "graph_candidate_k": request.graph_candidate_k,
                            "use_rerank": request.use_rerank,
                        },
                        "hydrator": {
                            "user_id": user_id,
                            "include_parent": request.include_parent,
                        },
                        "reranker": {
                            "top_k": request.top_k,
                            "use_rerank": request.use_rerank,
                            "min_score": request.min_score,
                        },
                    },
                    include_outputs_from={"rewriter", "retriever", "hydrator", "reranker"},
                )
        except Exception as exc:
            vector_err = self._unwrap_vector_error(exc)
            if vector_err is not None:
                raise vector_err from None
            raise VectorError(
                "retrieval_unavailable", "Vector retrieval dependency failed", 503
            ) from None
        total_ms = round(1000 * (perf_counter() - started))

        rewriter_out = outputs["rewriter"]
        retriever_out = outputs["retriever"]
        hydrator_out = outputs["hydrator"]
        reranker_out = outputs["reranker"]

        evidences = self._to_evidences(reranker_out["documents"])
        warnings = [*rewriter_out["warnings"], *reranker_out["warnings"]]
        # 拒答阈值只比较最高精排分。保留整组上下文，避免丢失多段证据。
        threshold = self._platform.settings.rerank_abstention_threshold
        if threshold is not None and request.use_rerank and hydrator_out["visible_count"]:
            if not reranker_out["rerank_applied"]:
                raise VectorError("rerank_unavailable", "无法取得精排分数进行拒答判断", 503)
            if evidences and evidences[0].rerank_score < threshold:
                evidences = []
                warnings.append("below_rerank_threshold")
        trace = VectorRetrievalTrace(
            original_query=request.query.strip(),
            effective_query=rewriter_out["effective_query"],
            mode=request.mode,
            candidate_count=retriever_out["candidate_count"],
            visible_count=hydrator_out["visible_count"],
            returned_count=len(evidences),
            rerank_applied=reranker_out["rerank_applied"],
            parent_hydrated=hydrator_out["parent_hydrated"],
            rewrite_ms=rewriter_out["rewrite_ms"],
            embed_ms=retriever_out["embed_ms"],
            search_ms=retriever_out["search_ms"],
            graph_ms=retriever_out["graph_ms"],
            graph_candidate_count=retriever_out["graph_candidate_count"],
            graph_seed_count=retriever_out["graph_seed_count"],
            graph_edge_count=retriever_out["graph_edge_count"],
            graph_new_candidate_count=retriever_out["graph_new_candidate_count"],
            visibility_ms=hydrator_out["visibility_ms"],
            rerank_ms=reranker_out["rerank_ms"],
            total_ms=total_ms,
        )
        response = VectorSearchResponse(
            query=request.query.strip(),
            effective_query=rewriter_out["effective_query"],
            evidences=evidences,
            trace=trace,
            warnings=warnings,
        )
        if _emit_trace:
            from ..eval_center.telemetry import build_rag_spans

            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_search",
                status="succeeded" if evidences else "insufficient_evidence",
                mode=request.mode,
                query=response.query,
                latency_ms=total_ms,
                spans=build_rag_spans(trace),
                scores={"retrieval_hit": 1.0 if evidences else 0.0},
                warnings=warnings,
            )
        return response

    async def _check_answer(self, user_id, request, answer, shown, spans):
        """统一同步和流式问答的发布校验，并记录生成校验阶段耗时。"""
        from ..eval_center.contracts import VectorSpanRecord

        async def search_gap(query: str) -> list[VectorEvidence]:
            followup = request.model_copy(update={"query": query, "rewrite_query": False})
            result = await self.search(user_id, followup, _emit_trace=False)
            return result.evidences

        if not request.strict_citations:
            if request.answer_mode == "verify_claim" and answer == "INSUFFICIENT":
                return answer, shown, VectorTokenUsage(), ["grounding_unsupported"]
            return answer, shown, VectorTokenUsage(), []
        started = perf_counter()
        result = await resolve_grounding(
            self.llm,
            request.query,
            answer,
            shown,
            search=search_gap,
            max_tokens=request.max_tokens,
            system_prompt=request.system_prompt,
            verify_claim=request.answer_mode == "verify_claim",
        )
        spans.append(
            VectorSpanRecord(
                span_name="rag.answer_grounding",
                component="VectorAnswerGrounding",
                openinference_kind="GUARDRAIL",
                status=(
                    "error"
                    if "grounding_unavailable" in result.warnings
                    else "blocked"
                    if "grounding_unsupported" in result.warnings
                    else "ok"
                ),
                start_ms=spans[-1].start_ms + spans[-1].duration_ms,
                duration_ms=round(1000 * (perf_counter() - started)),
                attributes={"outcome": ",".join(result.warnings) or "supported"},
            )
        )
        return result.text, result.evidences, result.usage, result.warnings

    async def answer(self, user_id: str, request: VectorAnswerRequest) -> VectorAnswerResponse:
        """检索可见证据，生成回答并校验引用。"""
        if not self.llm.enabled:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

        from ..eval_center.contracts import VectorSpanRecord
        from ..eval_center.telemetry import build_rag_spans, compute_grounding_scores

        started = perf_counter()
        try:
            retrieval = await self.search(user_id, request, _emit_trace=False)
        except VectorError as exc:
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_answer",
                status="failed",
                mode=request.mode,
                query=request.query.strip(),
                latency_ms=round(1000 * (perf_counter() - started)),
                warnings=[exc.code],
            )
            raise
        spans = build_rag_spans(retrieval.trace)
        if not retrieval.evidences:
            empty_warnings = list(retrieval.warnings)
            if "below_rerank_threshold" not in empty_warnings:
                empty_warnings.append("no_visible_evidence")
            empty_answer = (
                "INSUFFICIENT"
                if request.answer_mode == "verify_claim"
                else INSUFFICIENT_EVIDENCE_MESSAGE
            )
            total_ms = round(1000 * (perf_counter() - started))
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_answer",
                status="insufficient_evidence",
                mode=request.mode,
                query=retrieval.query,
                answer=empty_answer,
                latency_ms=total_ms,
                spans=spans,
                scores=compute_grounding_scores(
                    answer=empty_answer,
                    contexts=[],
                    valid_citations=0,
                    invalid_citations=0,
                ),
                warnings=empty_warnings,
            )
            return VectorAnswerResponse(
                status="insufficient_evidence",
                query=retrieval.query,
                effective_query=retrieval.effective_query,
                answer=empty_answer,
                citations=[],
                invalid_citations=[],
                evidences=[],
                trace=retrieval.trace,
                usage=VectorTokenUsage(),
                warnings=empty_warnings,
            )

        llm_started = perf_counter()
        if self.fact_model is not None:
            try:
                answer_text, shown, usage, ground_warnings = await answer_from_facts(
                    self.llm, self.fact_model, request, retrieval.evidences
                )
            except VectorError as exc:
                await self._platform.telemetry.record_trace(
                    user_id=user_id,
                    kind="rag_answer",
                    status="failed",
                    mode=request.mode,
                    query=request.query,
                    latency_ms=round(1000 * (perf_counter() - started)),
                    spans=spans,
                    warnings=[exc.code],
                )
                raise
        elif request.answer_mode == "verify_claim":
            shown = prepare_evidence(retrieval.query, retrieval.evidences)
            answer_text, usage = await classify_claim(
                self.llm,
                retrieval.query,
                shown,
                system_prompt=request.system_prompt,
                max_tokens=request.max_tokens,
            )
        else:
            messages, shown = VectorPromptBuilder.prepare(
                retrieval.query, retrieval.evidences, system_prompt=request.system_prompt
            )
            answer_text, usage = await self.llm.complete(
                messages,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
            )
        llm_ms = round(1000 * (perf_counter() - llm_started))
        spans.append(
            VectorSpanRecord(
                span_name="rag.verified_answer" if self.fact_model else "rag.llm_generate",
                component="VectorFactVerifier" if self.fact_model else "VectorLLMClient",
                openinference_kind="GUARDRAIL" if self.fact_model else "LLM",
                status="blocked" if self.fact_model and not shown else "ok",
                start_ms=retrieval.trace.total_ms,
                duration_ms=llm_ms,
                attributes={"model": self.llm.model or "", "total_tokens": usage.total_tokens or 0},
            )
        )
        if self.fact_model is None:
            answer_text, shown, extra_usage, ground_warnings = await self._check_answer(
                user_id, request, answer_text, shown, spans
            )
            usage = add_usage(usage, extra_usage)
        status, citations, invalid, cite_warnings = self._verify_answer(
            answer_text, shown, request.strict_citations, ground_warnings
        )
        spans.append(
            VectorSpanRecord(
                span_name="rag.citation_verify",
                component="VectorCitationVerifier",
                openinference_kind="GUARDRAIL",
                status="ok" if not invalid else "error",
                start_ms=spans[-1].start_ms + spans[-1].duration_ms,
                duration_ms=1,
                attributes={"valid": len(citations), "invalid": len(invalid)},
            )
        )
        total_ms = round(1000 * (perf_counter() - started))
        warnings = [*retrieval.warnings, *ground_warnings, *cite_warnings]
        await self._platform.telemetry.record_trace(
            user_id=user_id,
            kind="rag_answer",
            status=status,
            mode=request.mode,
            query=retrieval.query,
            answer=answer_text,
            latency_ms=total_ms,
            prompt_tokens=usage.prompt_tokens or 0,
            completion_tokens=usage.completion_tokens or 0,
            total_tokens=usage.total_tokens or 0,
            citation_count=len(citations),
            invalid_citation_count=len(invalid),
            spans=spans,
            scores=compute_grounding_scores(
                answer=answer_text,
                contexts=[ev.content for ev in shown],
                valid_citations=len(citations),
                invalid_citations=len(invalid),
            ),
            warnings=warnings,
        )
        return VectorAnswerResponse(
            status=status,
            query=retrieval.query,
            effective_query=retrieval.effective_query,
            answer=answer_text,
            citations=citations,
            invalid_citations=invalid,
            evidences=shown,
            trace=retrieval.trace,
            usage=usage,
            warnings=warnings,
            initial_evidences=retrieval.evidences,
        )

    @staticmethod
    def _verify_answer(answer, shown, strict, warnings):
        if "grounding_unavailable" in warnings:
            return "partial", [], [], []
        if "grounding_unsupported" in warnings:
            return "insufficient_evidence", [], [], []
        status, citations, invalid, citation_warnings = VectorCitationVerifier.verify(
            answer, shown, strict_citations=strict
        )
        return (
            "partial" if "grounding_partial" in warnings else status,
            citations,
            invalid,
            citation_warnings,
        )

    async def stream_answer(self, user_id: str, request: VectorAnswerRequest) -> AsyncIterator[str]:
        """通过 SSE 返回证据、文本增量和最终的核验引用。"""
        if self.fact_model is not None or request.answer_mode == "verify_claim":
            try:
                result = await self.answer(user_id, request)
            except VectorError as exc:
                yield _sse_event("error", {"code": exc.code, "message": str(exc)})
                return
            payload = result.model_dump(mode="json")
            yield _sse_event(
                "evidences",
                {
                    key: payload[key]
                    for key in ("query", "effective_query", "evidences", "trace", "warnings")
                },
            )
            yield _sse_event("delta", {"text": result.answer})
            yield _sse_event("final", payload)
            return
        if not self.llm.enabled:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)

        from ..eval_center.contracts import VectorSpanRecord
        from ..eval_center.telemetry import build_rag_spans, compute_grounding_scores

        started = perf_counter()
        try:
            retrieval = await self.search(user_id, request, _emit_trace=False)
        except VectorError as exc:
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_stream",
                status="failed",
                mode=request.mode,
                query=request.query.strip(),
                latency_ms=round(1000 * (perf_counter() - started)),
                warnings=[exc.code],
            )
            yield _sse_event("error", {"code": exc.code, "message": str(exc)})
            return
        except Exception:
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_stream",
                status="failed",
                mode=request.mode,
                query=request.query.strip(),
                latency_ms=round(1000 * (perf_counter() - started)),
                warnings=["retrieval_unavailable"],
            )
            yield _sse_event(
                "error",
                {"code": "retrieval_unavailable", "message": "Vector retrieval failed"},
            )
            return
        spans = build_rag_spans(retrieval.trace)
        messages, shown = VectorPromptBuilder.prepare(
            retrieval.query, retrieval.evidences, system_prompt=request.system_prompt
        )
        yield _sse_event(
            "evidences",
            {
                "query": retrieval.query,
                "effective_query": retrieval.effective_query,
                "evidences": [item.model_dump(mode="json") for item in shown],
                "trace": retrieval.trace.model_dump(mode="json"),
                "warnings": retrieval.warnings,
            },
        )
        if not retrieval.evidences:
            empty_warnings = list(retrieval.warnings)
            if "below_rerank_threshold" not in empty_warnings:
                empty_warnings.append("no_visible_evidence")
            total_ms = round(1000 * (perf_counter() - started))
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_stream",
                status="insufficient_evidence",
                mode=request.mode,
                query=retrieval.query,
                answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                latency_ms=total_ms,
                spans=spans,
                scores=compute_grounding_scores(
                    answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                    contexts=[],
                    valid_citations=0,
                    invalid_citations=0,
                ),
                warnings=empty_warnings,
            )
            yield _sse_event(
                "final",
                VectorAnswerResponse(
                    status="insufficient_evidence",
                    query=retrieval.query,
                    effective_query=retrieval.effective_query,
                    answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                    citations=[],
                    invalid_citations=[],
                    evidences=[],
                    trace=retrieval.trace,
                    usage=VectorTokenUsage(),
                    warnings=empty_warnings,
                ).model_dump(mode="json"),
            )
            return

        chunks: list[str] = []
        final_usage = VectorTokenUsage()
        llm_started = perf_counter()
        try:
            async for delta, usage in self.llm.stream(
                messages,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
            ):
                if delta:
                    chunks.append(delta)
                    if not request.strict_citations:
                        yield _sse_event("delta", {"text": delta})
                if usage is not None:
                    final_usage = usage
        except VectorError as exc:
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_stream",
                status="failed",
                mode=request.mode,
                query=retrieval.query,
                latency_ms=round(1000 * (perf_counter() - started)),
                spans=spans,
                warnings=[*retrieval.warnings, exc.code],
            )
            yield _sse_event("error", {"code": exc.code, "message": str(exc)})
            return

        llm_ms = round(1000 * (perf_counter() - llm_started))
        full_answer = "".join(chunks)
        spans.append(
            VectorSpanRecord(
                span_name="rag.llm_stream",
                component="VectorLLMClient",
                openinference_kind="LLM",
                status="ok",
                start_ms=retrieval.trace.total_ms,
                duration_ms=llm_ms,
                attributes={
                    "model": self.llm.model or "",
                    "total_tokens": final_usage.total_tokens or 0,
                },
            )
        )
        initial_refs = [item.ref_id for item in shown]
        full_answer, shown, extra_usage, ground_warnings = await self._check_answer(
            user_id, request, full_answer, shown, spans
        )
        final_usage = add_usage(final_usage, extra_usage)
        status, citations, invalid, cite_warnings = self._verify_answer(
            full_answer, shown, request.strict_citations, ground_warnings
        )
        if request.strict_citations:
            if initial_refs != [item.ref_id for item in shown] or any(
                item.fact_relations for item in shown
            ):
                yield _sse_event(
                    "evidences",
                    {
                        "query": retrieval.query,
                        "effective_query": retrieval.effective_query,
                        "evidences": [item.model_dump(mode="json") for item in shown],
                        "trace": retrieval.trace.model_dump(mode="json"),
                        "warnings": [*retrieval.warnings, *ground_warnings],
                    },
                )
            yield _sse_event("delta", {"text": full_answer})
        total_ms = round(1000 * (perf_counter() - started))
        warnings = [*retrieval.warnings, *ground_warnings, *cite_warnings]
        await self._platform.telemetry.record_trace(
            user_id=user_id,
            kind="rag_stream",
            status=status,
            mode=request.mode,
            query=retrieval.query,
            answer=full_answer,
            latency_ms=total_ms,
            prompt_tokens=final_usage.prompt_tokens or 0,
            completion_tokens=final_usage.completion_tokens or 0,
            total_tokens=final_usage.total_tokens or 0,
            citation_count=len(citations),
            invalid_citation_count=len(invalid),
            spans=spans,
            scores=compute_grounding_scores(
                answer=full_answer,
                contexts=[ev.content for ev in shown],
                valid_citations=len(citations),
                invalid_citations=len(invalid),
            ),
            warnings=warnings,
        )
        yield _sse_event(
            "final",
            VectorAnswerResponse(
                status=status,
                query=retrieval.query,
                effective_query=retrieval.effective_query,
                answer=full_answer,
                citations=citations,
                invalid_citations=invalid,
                evidences=shown,
                trace=retrieval.trace,
                usage=final_usage,
                warnings=warnings,
            ).model_dump(mode="json"),
        )
