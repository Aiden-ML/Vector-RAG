"""Expose authenticated, label-bounded Prometheus operational gauges."""

from hmac import compare_digest

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from .core.errors import VectorError, not_found
from .models import VERSION_STATES, DocVersion, ProcessingJob, VectorEvalRun, VectorTrace

router = APIRouter()
JOB_STATES = ("pending", "running", "succeeded", "failed", "cancelled")
TRACE_STATES = ("succeeded", "partial", "insufficient_evidence", "planned", "failed")
EVAL_STATES = ("pending", "running", "succeeded", "failed")


@router.get("/metrics", response_class=PlainTextResponse)
async def read_metrics(request: Request) -> PlainTextResponse:
    """Return persisted counts across workers without tenant labels or identifiers."""
    runtime = request.app.state.platform
    key = runtime.settings.metrics_token
    if not key:
        raise not_found()
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not compare_digest(
        token.encode(), key.get_secret_value().encode()
    ):
        raise VectorError("unauthorized", "Metrics authentication is required", 401)

    lines = []
    async with runtime.sessions() as session:
        for name, model, states in (
            ("vector_jobs", ProcessingJob, JOB_STATES),
            ("vector_document_versions", DocVersion, VERSION_STATES),
            ("vector_traces", VectorTrace, TRACE_STATES),
            ("vector_eval_runs", VectorEvalRun, EVAL_STATES),
        ):
            counts = dict(
                (
                    await session.execute(select(model.status, func.count()).group_by(model.status))
                ).all()
            )
            lines.append(f"# TYPE {name} gauge")
            for state in states:
                lines.append(f'{name}{{status="{state}"}} {counts.get(state, 0)}')
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
