"""Route Phoenix assistant completions through the authenticated Vector model catalog."""

from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from starlette.responses import StreamingResponse

from .agent.anthropic_transport import AnthropicMessagesTransport
from .api_support import Runtime
from .core.auth import is_owner_id, verified_bearer_claims
from .core.errors import VectorError
from .models import UserModel

router = APIRouter(prefix="/v1/eval/assistant-model")


def assistant_actor(request: Request, runtime: Runtime) -> tuple[str, UUID | None]:
    """Accept only signed identities delegated by the Vector assistant proxy."""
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


AssistantActor = Annotated[str, Depends(assistant_actor)]


@router.get("")
async def assistant_model(actor: AssistantActor, runtime: Runtime):
    """Resolve the assistant's selection or the current user's default model."""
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
    """Send JSON or SSE completions using the model pinned for this assistant turn."""
    user, selected_id = actor
    if selected_id is not None and selected_id != configuration_id:
        raise VectorError("forbidden", "The assistant was delegated a different model", 403)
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
