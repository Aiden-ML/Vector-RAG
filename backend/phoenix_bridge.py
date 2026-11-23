"""Launch Phoenix 23 with Vector routing for embedded assistant turns.

The normal Phoenix API and standalone assistant retain their native behavior.
The Vector proxy uses the reserved route prefix and supplies the signed actor.
"""

import re
from contextvars import ContextVar
from os import environ
from uuid import UUID

import httpx
from openai import AsyncOpenAI
from openinference.instrumentation import OITracer, TraceConfig
from opentelemetry.trace import NoOpTracerProvider
from phoenix.db.models import AgentSession
from phoenix.db.types.model_provider import ModelProvider
from phoenix.server.agents.exceptions import ProviderConfigError, ProviderCredentialsError
from phoenix.server.agents.pydantic_ai import OpenInferenceModelWrapper
from phoenix.server.api.routers import agents
from phoenix.server.cli.commands import serve
from phoenix.server.main import main
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from sqlalchemy import or_, update
from starlette.responses import JSONResponse

PREFIX = "/vector-assistant"
TURN = re.compile(r"/v1/agent_sessions/[^/]+/(?:chat|compact)")
ACTOR_HEADER = b"x-vector-assistant-token"
ACTOR: ContextVar[str | None] = ContextVar("vector_assistant_actor", default=None)
MODEL_ALIAS = "Vector"
MODEL_ROUTER = environ.get(
    "VECTOR_ASSISTANT_MODEL_URL", "http://127.0.0.1:8000/v1/eval/assistant-model"
).rstrip("/")

native_create_app = serve.create_app
native_build_model = agents.build_model


class VectorAssistantRoutes:
    """Scope the delegated actor to one native assistant turn, including its stream."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        root = scope.get("root_path", "").rstrip("/")
        path = scope["path"]
        base = root if root and path.startswith(f"{root}/") else ""
        route = path[len(base) :]
        if route == f"{PREFIX}/status" and scope["method"] == "GET":
            response = JSONResponse({"routing": "vector"})
            await response(scope, receive, send)
            return
        if not route.startswith(f"{PREFIX}/"):
            await self.app(scope, receive, send)
            return
        target = route[len(PREFIX) :]
        if scope["method"] != "POST" or not TURN.fullmatch(target):
            await JSONResponse({"detail": "Unknown assistant route"}, 404)(scope, receive, send)
            return
        headers = dict(scope["headers"])
        auth_token = headers.get(ACTOR_HEADER, b"").decode("ascii", errors="ignore")
        if not auth_token:
            await JSONResponse({"detail": "Vector authentication is required"}, 401)(
                scope, receive, send
            )
            return
        forwarded = {
            **scope,
            "path": f"{base}{target}",
            "raw_path": scope.get("raw_path", path.encode()).replace(PREFIX.encode(), b"", 1),
            "headers": [(key, value) for key, value in scope["headers"] if key != ACTOR_HEADER],
        }
        token = ACTOR.set(auth_token)
        try:
            await self.app(forwarded, receive, send)
        finally:
            ACTOR.reset(token)


async def build_vector_model(model, *, db, decrypt, tracer_provider=None):
    """Use the authenticated Vector model for embedded turns and native routing elsewhere."""
    actor = ACTOR.get()
    if actor is None:
        return await native_build_model(
            model, db=db, decrypt=decrypt, tracer_provider=tracer_provider
        )
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.get(MODEL_ROUTER, headers={"Authorization": f"Bearer {actor}"})
        if response.status_code == 409:
            raise ProviderCredentialsError("Choose a model in Vector settings.")
        response.raise_for_status()
        profile = response.json()
        model_id = profile["model_id"]
        configuration_id = UUID(profile["id"])
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
        raise ProviderConfigError("The Vector model router is unavailable.") from error

    provider = OpenAIProvider(
        openai_client=AsyncOpenAI(
            base_url=f"{MODEL_ROUTER}/{configuration_id}",
            api_key=actor,
            max_retries=0,
        )
    )
    tracer = OITracer(
        (tracer_provider or NoOpTracerProvider()).get_tracer(__name__), config=TraceConfig()
    )
    return OpenInferenceModelWrapper(OpenAIChatModel(model_id, provider=provider), tracer=tracer)


def create_vector_app(*args, **kwargs):
    """Use Phoenix's normal CLI and startup hooks with the reserved routes installed."""

    async def inherit_model_for_existing_sessions():
        # Phoenix checks credentials against the stored model in the browser.
        # This routing alias has no native credential requirements.
        async with kwargs["db"]() as session:
            await session.execute(
                update(AgentSession)
                .where(
                    or_(
                        AgentSession.model_provider != ModelProvider.OLLAMA,
                        AgentSession.model_name != MODEL_ALIAS,
                        AgentSession.custom_provider_id.is_not(None),
                    )
                )
                .values(
                    model_provider=ModelProvider.OLLAMA,
                    model_name=MODEL_ALIAS,
                    custom_provider_id=None,
                    updated_at=AgentSession.updated_at,
                )
            )

    kwargs["startup_callbacks"] = (
        *kwargs.get("startup_callbacks", ()),
        inherit_model_for_existing_sessions,
    )
    return VectorAssistantRoutes(native_create_app(*args, **kwargs))


if __name__ == "__main__":
    agents.build_model = build_vector_model
    serve.create_app = create_vector_app
    main()
