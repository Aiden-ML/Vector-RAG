"""Receive authenticated evaluation decisions for staged versions."""

from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import Field

from .api_support import Input, Runtime, User
from .catalog import get_document, get_version
from .core.db import lock
from .core.errors import VectorError, not_found
from .models import ProcessingJob

router = APIRouter(prefix="/v1/data")


class EvaluationDecision(Input):
    evaluation_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
    passed: bool


@router.post("/documents/{doc_id}/versions/{version}/evaluation", status_code=202)
async def record_evaluation(
    doc_id: UUID,
    version: int,
    body: EvaluationDecision,
    user: User,
    runtime: Runtime,
    evaluator_token: Annotated[str | None, Header(alias="X-Evaluation-Token")] = None,
):
    """Accept one decision per version and enqueue publication or staged-vector cleanup."""
    configured = runtime.settings.evaluation_token
    if not configured:
        raise not_found()
    if not compare_digest((evaluator_token or "").encode(), configured.get_secret_value().encode()):
        raise VectorError("unauthorized", "Evaluator authentication is required", 401)

    async with runtime.sessions.begin() as session:
        await lock(session, "document", user, doc_id)
        document = await get_document(session, user, doc_id)
        entry = await get_version(session, user, doc_id, version)
        if document.deleted_at is not None:
            raise not_found()
        existing = entry.provenance.get("evaluation")
        decision = body.model_dump()
        if existing:
            if any(existing[key] != value for key, value in decision.items()):
                raise VectorError("evaluation_conflict", "A decision already exists", 409)
            return existing
        if entry.status != "evaluating":
            raise VectorError(
                "version_not_evaluating", "The version is not awaiting evaluation", 409
            )

        kind = "project" if body.passed else "delete"
        if not body.passed:
            entry.status = "failed"
        job = ProcessingJob(user_id=user, doc_id=doc_id, version=version, kind=kind)
        session.add(job)
        await session.flush()
        decision["job_id"] = str(job.id)
        entry.provenance = {**entry.provenance, "evaluation": decision}
        return decision
