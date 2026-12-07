"""提供检索与问答所需的鉴权 HTTP 和 SSE 接口。"""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from .api_support import Runtime, User
from .core.errors import VectorError
from .rag import (
    VectorAnswerRequest,
    VectorAnswerResponse,
    VectorCapabilitiesResponse,
    VectorSearchRequest,
    VectorSearchResponse,
)

router = APIRouter(prefix="/v1/rag", tags=["Vector RAG"])


@router.get("/capabilities", response_model=VectorCapabilitiesResponse)
async def rag_capabilities(user: User, runtime: Runtime) -> VectorCapabilitiesResponse:
    """返回当前启用的检索、重排与模型能力。"""
    _ = user
    return runtime.rag.capabilities()


@router.post("/search", response_model=VectorSearchResponse)
async def rag_search(
    body: VectorSearchRequest, user: User, runtime: Runtime
) -> VectorSearchResponse:
    """运行仅限当前账户的检索，并以 PostgreSQL 的版本状态核验结果可见性。"""
    return await runtime.rag.search(user, body)


@router.post("/answer", response_model=VectorAnswerResponse)
async def rag_answer(
    body: VectorAnswerRequest, user: User, runtime: Runtime
) -> VectorAnswerResponse:
    """检索当前账户可见的证据，生成回答并核验引用。"""
    return await runtime.rag.answer(user, body)


@router.post("/answer/stream")
async def rag_answer_stream(body: VectorAnswerRequest, user: User, runtime: Runtime):
    """通过 SSE 返回证据、回答增量和核验后的引用。"""
    if not runtime.rag.llm.enabled:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    return StreamingResponse(
        runtime.rag.stream_answer(user, body),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
