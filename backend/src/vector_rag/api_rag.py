"""提供检索与问答所需的鉴权 HTTP 和 SSE 接口。"""

from copy import copy
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from .agent.knowledge_model import _active_user_model, knowledge_client
from .api_support import Runtime, User
from .core.errors import VectorError
from .rag import (
    VectorAnswerRequest,
    VectorAnswerResponse,
    VectorCapabilitiesResponse,
    VectorSearchRequest,
    VectorSearchResponse,
)
from .rag.contracts import VectorRelationshipBatch
from .rag.graph import save_relationships
from .rag.pipeline import VectorRAGService

router = APIRouter(prefix="/v1/rag", tags=["Vector RAG"])


@router.post("/relationships")
async def register_rag_relationships(
    body: VectorRelationshipBatch, user: User, runtime: Runtime
) -> dict[str, int]:
    """给当前账户登记已核实的业务关系，证据必须是已发布的切片。"""
    return {"created": await save_relationships(runtime, user, body.relationships)}


async def account_rag(user: User, runtime: Runtime):
    """在请求范围内绑定账户默认模型，流结束后释放客户端，复用精排和核验并发限制。"""
    override = await runtime.agent.resolve_user_model(user)
    if override is None:
        yield runtime.rag
        return
    token = _active_user_model.set(override)
    try:
        async with knowledge_client(runtime) as client:
            service = copy(runtime.rag)
            service.llm = client
            service._pipeline = service._build_pipeline()
            yield service
    finally:
        _active_user_model.reset(token)


AccountRAG = Annotated[VectorRAGService, Depends(account_rag)]


@router.get("/capabilities", response_model=VectorCapabilitiesResponse)
async def rag_capabilities(user: User, service: AccountRAG) -> VectorCapabilitiesResponse:
    """返回当前启用的检索、重排与模型能力。"""
    _ = user
    return service.capabilities()


@router.post("/search", response_model=VectorSearchResponse)
async def rag_search(
    body: VectorSearchRequest, user: User, service: AccountRAG
) -> VectorSearchResponse:
    """运行仅限当前账户的检索，并以 PostgreSQL 的版本状态核验结果可见性。"""
    return await service.search(user, body)


@router.post("/answer", response_model=VectorAnswerResponse)
async def rag_answer(
    body: VectorAnswerRequest, user: User, service: AccountRAG
) -> VectorAnswerResponse:
    """检索当前账户可见的证据，生成回答并核验引用。"""
    return await service.answer(user, body)


@router.post("/answer/stream")
async def rag_answer_stream(body: VectorAnswerRequest, user: User, service: AccountRAG):
    """通过 SSE 返回证据、回答增量和核验后的引用。"""
    if not service.llm.enabled:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    return StreamingResponse(
        service.stream_answer(user, body),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
