"""通过统一模型目录处理评测助手的模型查询和对话请求。"""

import json
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy import select
from starlette.responses import StreamingResponse

from .agent.anthropic_transport import AnthropicMessagesTransport
from .api_support import Input, Runtime, User
from .core.auth import is_owner_id, verified_bearer_claims
from .core.errors import VectorError
from .models import UserModel

router = APIRouter(prefix="/v1/eval/assistant-model")


class VectorEvalAssistantInput(Input):
    """使用共享模型目录分析当前账户的评测运行。"""

    message: str = Field(min_length=1, max_length=4000)
    model_id: UUID | None = None
    eval_id: UUID | None = None


@router.post("/analyze")
async def analyze_evaluation(body: VectorEvalAssistantInput, user: User, runtime: Runtime):
    """只读分析当前账户的评测汇总。模型使用主界面的同一套模型配置。"""
    context = "No evaluation run was selected."
    if body.eval_id:
        run = await runtime.eval_center.get_run(user, body.eval_id)
        context = (
            f"Target: {run.target}; status: {run.status}; passed: {run.passed_count}/"
            f"{run.sample_count}; metrics: {run.metrics}; thresholds: {run.thresholds}."
        )
    response = await _model_completion(
        user,
        body.model_id,
        {
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You analyze Vector RAG evaluation results. Answer in the user's language. "
                        "Ground conclusions in supplied metrics; identify missing evidence. "
                        "Do not claim to have changed data or run tests. " + context
                    ),
                },
                {"role": "user", "content": body.message},
            ],
            "stream": False,
        },
        runtime,
    )
    try:
        content = json.loads(response.body)["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError
    except (ValueError, TypeError, AttributeError, KeyError, IndexError):
        raise VectorError(
            "model_response_invalid", "The model returned no usable answer", 502
        ) from None
    return {"answer": content}


def assistant_actor(request: Request, runtime: Runtime) -> tuple[str, UUID | None]:
    """验证网关签发的委托身份，返回账户和可选的模型配置 ID。"""
    claims = verified_bearer_claims(runtime.settings, request.headers.get("Authorization"))
    if not claims or not is_owner_id(claims["sub"]):
        raise VectorError("unauthorized", "Valid authentication is required", 401)
    if claims.get("purpose") != "phoenix-assistant":
        raise VectorError("forbidden", "Assistant delegation is required", 403)
    selection = claims.get("model_configuration_id")
    try:
        return claims["sub"], UUID(selection) if selection else None
    except (ValueError, TypeError, AttributeError):
        raise VectorError("invalid_model", "Invalid assistant model selection", 422) from None


AssistantActor = Annotated[tuple[str, UUID | None], Depends(assistant_actor)]


@router.get("")
async def assistant_model(actor: AssistantActor, runtime: Runtime):
    """返回当前账户选中的模型，未指定时查询该账户的默认模型。"""
    user, selected_id = actor
    selection = UserModel.id == selected_id if selected_id else UserModel.is_default.is_(True)
    async with runtime.sessions() as session:
        default = (
            await session.execute(
                select(UserModel.id, UserModel.model_id)
                .where(UserModel.user_id == user, selection)
                .order_by(UserModel.created_at.desc(), UserModel.id)
                .limit(1)
            )
        ).one_or_none()
    if default is None:
        raise VectorError("model_unconfigured", "Choose an available model in Vector settings", 409)
    return {"id": default.id, "model_id": default.model_id}


@router.post("/{configuration_id}/chat/completions")
async def complete(configuration_id: UUID, body: dict, actor: AssistantActor, runtime: Runtime):
    """用本轮选中的模型生成回复，按请求返回 JSON 或 SSE 流。"""
    user, selected_id = actor
    if selected_id is not None and selected_id != configuration_id:
        raise VectorError("forbidden", "The assistant was delegated a different model", 403)
    return await _model_completion(user, configuration_id, body, runtime)


async def _model_completion(user: str, configuration_id: UUID | None, body: dict, runtime: Runtime):
    model = await runtime.agent.resolve_user_model(user, configuration_id=configuration_id)
    if model is None:
        raise VectorError("model_unconfigured", "The Vector model is unavailable", 409)
    protocol, model_id, base_url, api_key = model
    request = runtime.http.build_request(
        "POST",
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={**body, "model": model_id},
        timeout=runtime.settings.llm_timeout_seconds,
    )
    try:
        if protocol == "anthropic":
            transport = AnthropicMessagesTransport(
                base_url=base_url, api_key=api_key, inner_client=runtime.http
            )
            upstream = await transport.handle_async_request(request)
        else:
            upstream = await runtime.http.send(request, stream=True)
        if not upstream.is_success:
            await upstream.aclose()
            raise VectorError("model_request_failed", "The Vector model rejected the request", 502)
        if "text/event-stream" in upstream.headers.get("content-type", ""):

            async def stream():
                try:
                    async for chunk in upstream.aiter_bytes():
                        yield chunk
                finally:
                    await upstream.aclose()

            return StreamingResponse(stream(), media_type="text/event-stream")
        try:
            return Response(await upstream.aread(), media_type="application/json")
        finally:
            await upstream.aclose()
    except httpx.HTTPError:
        raise VectorError("model_request_failed", "Could not reach the Vector model", 502) from None
