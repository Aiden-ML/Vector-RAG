"""共享当前轮次的模型选择，保证候选提取和回答校验使用相同的用户路由。"""

from contextlib import asynccontextmanager
from contextvars import ContextVar

from pydantic import SecretStr

from ..rag.clients import VectorLLMClient
from .anthropic_transport import AnthropicMessagesTransport

_active_user_model: ContextVar[tuple[str, str, str, str] | None] = ContextVar(
    "_active_user_model", default=None
)


@asynccontextmanager
async def knowledge_client(platform):
    """复用默认客户端，仅回收本轮临时创建的用户客户端。"""
    override = _active_user_model.get()
    llm = platform.rag.llm
    if override is not None:
        protocol, model_id, base_url, api_key = override
        transport = platform.model_transport
        if protocol == "anthropic":
            transport = AnthropicMessagesTransport(
                base_url=base_url, api_key=api_key, inner_client=platform.http
            )
        settings = platform.settings.model_copy(
            update={
                "llm_model": model_id,
                "llm_base_url": base_url,
                "llm_api_key": SecretStr(api_key),
            }
        )
        llm = VectorLLMClient(settings, transport)
    try:
        yield llm
    finally:
        if override is not None:
            await llm.close()
