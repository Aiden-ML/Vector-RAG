"""FastAPI application for the Vector data platform."""

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .api_catalog import router as catalog_router
from .core.config import get_settings
from .core.embeddings import COLLECTION
from .core.errors import VectorError
from .platform import Platform

log = logging.getLogger(__name__)
REQUEST_LIMIT_MESSAGE = "Request exceeds the configured size limit"


def error_response(request_id: str, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "request_id": request_id}, status_code=status
    )


class RequestEnvelope:
    """Bound streamed request bodies and attach a safe, consistent response ID."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        limit = scope["app"].state.platform.settings.max_upload_bytes + 256_000
        length = Headers(scope=scope).get("content-length")
        received = 0
        started = False

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413)
            return message

        async def add_request_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        if length is not None and not length.isdecimal():
            response = error_response(request_id, 400, "invalid_length", "Invalid Content-Length")
        elif length is not None and int(length) > limit:
            response = error_response(request_id, 413, "request_limit", REQUEST_LIMIT_MESSAGE)
        else:
            try:
                await self.app(scope, bounded_receive, add_request_id)
                return
            except Exception as exc:
                log.error("Request %s failed (%s)", request_id, type(exc).__name__)
                if started:
                    return
                response = error_response(request_id, 500, "internal_error", "The operation failed")
        await response(scope, receive, add_request_id)


def create_app(platform: Platform | None = None) -> FastAPI:
    """Construct the app. An injected platform belongs to the caller."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if platform is not None:
            yield
            return
        runtime = Platform(get_settings())
        app.state.platform = runtime
        try:
            yield
        finally:
            await runtime.close()

    app = FastAPI(title="Vector Platform", lifespan=lifespan)
    if platform is not None:
        app.state.platform = platform
    raw_cors = (
        platform.settings.cors_allowed_origins
        if platform is not None
        else os.environ.get(
            "VRAG_CORS_ALLOWED_ORIGINS",
            "http://localhost:3090,http://127.0.0.1:3090,http://localhost:3000,http://127.0.0.1:3000",
        )
    )
    cors_origins = [origin.strip() for origin in raw_cors.split(",") if origin.strip()]
    app.add_middleware(RequestEnvelope)
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )

    @app.exception_handler(VectorError)
    async def business_error(request: Request, exc: VectorError):
        return error_response(request.state.request_id, exc.status, exc.code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error_response(
            request.state.request_id, 422, "invalid_request", "Request validation failed"
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if exc.status_code == 413:
            return error_response(
                request.state.request_id, 413, "request_limit", REQUEST_LIMIT_MESSAGE
            )
        return error_response(
            request.state.request_id,
            exc.status_code,
            "http_error",
            "The request could not be completed",
        )

    @app.get("/health/live")
    async def liveness():
        return {"status": "ok"}

    @app.get("/health")
    @app.get("/health/ready")
    async def readiness():
        runtime: Platform = app.state.platform

        async def postgres():
            async with runtime.sessions() as session:
                await session.execute(text("SELECT 1"))

        try:
            async with asyncio.timeout(3):
                async with asyncio.TaskGroup() as checks:
                    checks.create_task(postgres())
                    checks.create_task(runtime.vectors.client.get_collection(COLLECTION))
        except Exception:
            raise VectorError(
                "dependency_unavailable", "PostgreSQL or the Qdrant collection is unavailable", 503
            ) from None
        return {"status": "ok"}

    app.include_router(catalog_router)
    from .api_agent import router as agent_router
    from .api_auth import router as auth_router
    from .api_database import router as database_router
    from .api_eval import router as eval_router
    from .api_eval_assistant_model import router as eval_assistant_model_router
    from .api_models import router as models_router
    from .api_permissions import router as permissions_router
    from .api_rag import router as rag_router
    from .dashboard import router as dashboard_router
    from .evaluation import router as evaluation_router
    from .metrics import router as metrics_router

    app.include_router(agent_router)
    app.include_router(auth_router)
    app.include_router(database_router)
    app.include_router(eval_router)
    app.include_router(eval_assistant_model_router)
    app.include_router(models_router)
    app.include_router(permissions_router)
    app.include_router(rag_router)
    app.include_router(dashboard_router)
    app.include_router(evaluation_router)
    app.include_router(metrics_router)
    return app


app = create_app()


def main() -> None:
    """Serve the API with a psycopg-compatible event loop."""
    import uvicorn

    settings = get_settings()
    loop = "vector_rag.main:selector_loop" if sys.platform == "win32" else "auto"
    uvicorn.run(
        "vector_rag.main:app",
        host=settings.api_host,
        port=settings.api_port,
        loop=loop,
        access_log=False,
    )


def selector_loop():
    import asyncio

    return asyncio.SelectorEventLoop()


if __name__ == "__main__":
    main()
