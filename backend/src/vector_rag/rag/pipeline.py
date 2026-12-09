"""Orchestrate the Vector RAG Haystack AsyncPipeline for retrieval, Q&A and SSE streaming."""

import json
from collections.abc import AsyncIterator
from time import perf_counter
from uuid import UUID

import haystack
from haystack import AsyncPipeline
from haystack import Document as HaystackDocument

from ..core.embeddings import COLLECTION, DENSE_DIMENSIONS
from ..core.errors import VectorError
from ..platform import Platform
from .citations import VectorCitationVerifier, VectorPromptBuilder
from .clients import VectorLLMClient, VectorRerankClient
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
)

INSUFFICIENT_EVIDENCE_MESSAGE = (
    "No verified Vector knowledge-base evidence matched this query. "
    "Try broadening your search terms or uploading relevant documents first."
)


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


class VectorRAGService:
    """High-level Vector RAG service built on Haystack AsyncPipeline and Qdrant."""

    def __init__(self, platform: Platform):
        self._platform = platform
        self.llm = VectorLLMClient(platform.settings, platform.http)
        self.reranker = VectorRerankClient(platform.settings, platform.http)
        self._pipeline = self._build_pipeline()

    @property
    def llm_enabled(self) -> bool:
        return self.llm.enabled

    def _build_pipeline(self) -> AsyncPipeline:
        pipeline = AsyncPipeline()
        pipeline.add_component("rewriter", VectorQueryRewriter(self.llm))
        pipeline.add_component("retriever", VectorQdrantHybridRetriever(self._platform))
        pipeline.add_component("hydrator", VectorVisibilityHydrator(self._platform))
        pipeline.add_component("reranker", VectorReranker(self.reranker))

        pipeline.connect("rewriter.effective_query", "retriever.query")
        pipeline.connect("retriever.documents", "hydrator.documents")
        pipeline.connect("rewriter.effective_query", "reranker.query")
        pipeline.connect("hydrator.documents", "reranker.documents")
        return pipeline

    def capabilities(self) -> VectorCapabilitiesResponse:
        """Describe active Vector RAG capabilities without revealing credentials."""
        settings = self._platform.settings
        return VectorCapabilitiesResponse(
            haystack_version=haystack.__version__,
            collection=COLLECTION,
            embedding_model=settings.embedding_model,
            dense_dimensions=DENSE_DIMENSIONS,
            retrieval_modes=["hybrid", "dense", "sparse"],
            rerank_enabled=self.reranker.enabled,
            rerank_model=self.reranker.model,
            llm_enabled=self.llm.enabled,
            llm_model=self.llm.model,
            pipeline_components=list(self._pipeline.graph.nodes),
        )

    @staticmethod
    def _to_evidences(documents: list[HaystackDocument]) -> list[VectorEvidence]:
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

    async def search(
        self, user_id: str, request: VectorSearchRequest, *, _emit_trace: bool = True
    ) -> VectorSearchResponse:
        """Execute the Haystack retrieval pipeline scoped strictly to the authenticated user."""
        started = perf_counter()
        try:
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
                        "filters": request.filters,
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

    async def answer(self, user_id: str, request: VectorAnswerRequest) -> VectorAnswerResponse:
        """Retrieve verified Vector evidences and generate a citation-checked grounded answer."""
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
            total_ms = round(1000 * (perf_counter() - started))
            await self._platform.telemetry.record_trace(
                user_id=user_id,
                kind="rag_answer",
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
                warnings=[*retrieval.warnings, "no_visible_evidence"],
            )
            return VectorAnswerResponse(
                status="insufficient_evidence",
                query=retrieval.query,
                effective_query=retrieval.effective_query,
                answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                citations=[],
                invalid_citations=[],
                evidences=[],
                trace=retrieval.trace,
                usage=VectorTokenUsage(),
                warnings=[*retrieval.warnings, "no_visible_evidence"],
            )

        messages = VectorPromptBuilder.build_messages(
            retrieval.query,
            retrieval.evidences,
            system_prompt=request.system_prompt,
        )
        llm_started = perf_counter()
        answer_text, usage = await self.llm.complete(
            messages,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
        )
        llm_ms = round(1000 * (perf_counter() - llm_started))
        status, citations, invalid, cite_warnings = VectorCitationVerifier.verify(
            answer_text,
            retrieval.evidences,
            strict_citations=request.strict_citations,
        )
        spans.append(
            VectorSpanRecord(
                span_name="rag.llm_generate",
                component="VectorLLMClient",
                openinference_kind="LLM",
                status="ok",
                start_ms=retrieval.trace.total_ms,
                duration_ms=llm_ms,
                attributes={"model": self.llm.model or "", "total_tokens": usage.total_tokens or 0},
            )
        )
        spans.append(
            VectorSpanRecord(
                span_name="rag.citation_verify",
                component="VectorCitationVerifier",
                openinference_kind="GUARDRAIL",
                status="ok" if not invalid else "error",
                start_ms=retrieval.trace.total_ms + llm_ms,
                duration_ms=1,
                attributes={"valid": len(citations), "invalid": len(invalid)},
            )
        )
        total_ms = round(1000 * (perf_counter() - started))
        warnings = [*retrieval.warnings, *cite_warnings]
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
                contexts=[ev.parent_content or ev.content for ev in retrieval.evidences],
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
            evidences=retrieval.evidences,
            trace=retrieval.trace,
            usage=usage,
            warnings=warnings,
        )

    async def stream_answer(self, user_id: str, request: VectorAnswerRequest) -> AsyncIterator[str]:
        """Stream Vector evidences, LLM text deltas, and final verified citations over SSE."""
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
        yield _sse_event(
            "evidences",
            {
                "query": retrieval.query,
                "effective_query": retrieval.effective_query,
                "evidences": [item.model_dump(mode="json") for item in retrieval.evidences],
                "trace": retrieval.trace.model_dump(mode="json"),
                "warnings": retrieval.warnings,
            },
        )
        if not retrieval.evidences:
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
                warnings=[*retrieval.warnings, "no_visible_evidence"],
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
                    warnings=[*retrieval.warnings, "no_visible_evidence"],
                ).model_dump(mode="json"),
            )
            return

        messages = VectorPromptBuilder.build_messages(
            retrieval.query,
            retrieval.evidences,
            system_prompt=request.system_prompt,
        )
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
        status, citations, invalid, cite_warnings = VectorCitationVerifier.verify(
            full_answer,
            retrieval.evidences,
            strict_citations=request.strict_citations,
        )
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
        total_ms = round(1000 * (perf_counter() - started))
        warnings = [*retrieval.warnings, *cite_warnings]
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
                contexts=[ev.parent_content or ev.content for ev in retrieval.evidences],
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
                evidences=retrieval.evidences,
                trace=retrieval.trace,
                usage=final_usage,
                warnings=warnings,
            ).model_dump(mode="json"),
        )
