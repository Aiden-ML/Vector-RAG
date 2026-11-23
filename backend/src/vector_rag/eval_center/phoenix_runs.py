"""Execute versioned Phoenix experiments through Vector's existing evaluation queue."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
from phoenix.client import AsyncClient
from sqlalchemy import func, select

from ..core.errors import VectorError, not_found
from ..models import ProcessingJob, VectorEvalRun
from ..platform import Platform
from ..queue import Lease, fenced, finish
from .contracts import (
    PhoenixEvalDataset,
    PhoenixEvalExperiment,
    PhoenixEvalRunRequest,
    VectorEvalCaseInput,
    VectorEvalSampleResult,
)


def _case(example: dict) -> VectorEvalCaseInput:
    reference = example.get("output") or {}
    metadata = example.get("metadata") or {}
    expected_answer = reference.get("expected_answer")
    expect_refusal = metadata.get("expect_refusal") is True
    if not expect_refusal and not (isinstance(expected_answer, str) and expected_answer.strip()):
        raise ValueError("Phoenix examples require an expected answer or an explicit refusal")
    return VectorEvalCaseInput(
        question=example["input"]["question"],
        ground_truth=expected_answer,
        expect_refusal=expect_refusal,
    )


def _passed(output: dict) -> bool:
    return output["passed"]


def _citation_accuracy(output: dict) -> float:
    return output["citation_accuracy"]


class PhoenixEvaluationRuns:
    """Run one allowlisted dataset for its configured Vector account."""

    def __init__(self, platform: Platform):
        self._platform = platform

    def _dataset_id(self, user_id: str) -> str:
        settings = self._platform.settings
        if not (
            settings.phoenix_api_url
            and settings.phoenix_eval_dataset_id
            and settings.phoenix_eval_owner == user_id
        ):
            raise not_found()
        return settings.phoenix_eval_dataset_id

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[AsyncClient]:
        settings = self._platform.settings
        headers = {}
        if settings.phoenix_api_key:
            headers["Authorization"] = f"Bearer {settings.phoenix_api_key.get_secret_value()}"
        async with httpx.AsyncClient(
            base_url=settings.phoenix_api_url or "", headers=headers, timeout=15
        ) as transport:
            yield AsyncClient(http_client=transport)

    async def dataset(self, user_id: str, version_id: str | None = None) -> PhoenixEvalDataset:
        """Read and validate the configured dataset before it can be queued."""
        dataset_id = self._dataset_id(user_id)
        try:
            async with self._client() as client:
                dataset = await client.datasets.get_dataset(
                    dataset={"id": dataset_id}, version_id=version_id
                )
        except httpx.HTTPError as exc:
            raise VectorError(
                "phoenix_unavailable", "Could not load the Phoenix dataset", 502
            ) from exc
        if dataset.id != dataset_id or not 1 <= len(dataset.examples) <= 50:
            raise VectorError("phoenix_dataset_invalid", "Expected 1–50 Phoenix examples", 422)
        try:
            for example in dataset.examples:
                _case(example)
        except (KeyError, TypeError, ValueError) as exc:
            raise VectorError(
                "phoenix_dataset_invalid",
                "Each sample needs input.question and output.expected_answer or metadata.expect_refusal",
                422,
            ) from exc
        return PhoenixEvalDataset(
            id=dataset.id,
            name=dataset.name,
            version_id=dataset.version_id,
            sample_count=len(dataset.examples),
        )

    async def enqueue(self, user_id: str, request: PhoenixEvalRunRequest) -> VectorEvalRun:
        """Persist the version and submit one job to the existing worker."""
        dataset = await self.dataset(user_id, request.dataset_version_id)
        async with self._platform.sessions.begin() as session:
            run = VectorEvalRun(
                user_id=user_id,
                name=request.name,
                target="agent",
                sample_count=dataset.sample_count,
                phoenix=PhoenixEvalExperiment(
                    dataset_id=dataset.id,
                    dataset_version_id=dataset.version_id,
                ).model_dump(),
            )
            session.add(run)
            await session.flush()
            session.add(
                ProcessingJob(
                    user_id=user_id,
                    kind="eval_run",
                    payload={"eval_run_id": str(run.id), "engine": "phoenix"},
                )
            )
            await session.refresh(run)
            return run

    async def execute(
        self,
        lease: Lease,
        run_id: UUID,
        evaluate: Callable[[VectorEvalCaseInput], Awaitable[VectorEvalSampleResult]],
    ) -> None:
        """Resume the same Phoenix experiment on retries and finish under the job lease."""
        async with self._platform.sessions.begin() as session:
            await fenced(session, lease)
            row = await session.get(VectorEvalRun, (run_id, lease.user_id))
            assert row is not None
            experiment = PhoenixEvalExperiment.model_validate(row.phoenix)
            expected_count = row.sample_count
            name = f"{row.name} [{run_id}]"
            row.status = "running"
        if self._dataset_id(lease.user_id) != experiment.dataset_id:
            raise not_found()

        async def task(example):
            # Reuse the Vector regression policy. Phoenix only receives reviewable outputs.
            sample = await evaluate(_case(example))
            if sample.status == "failed":
                raise RuntimeError("Vector Agent evaluation failed")
            return {
                "answer": sample.answer,
                "passed": sample.passed,
                "citation_accuracy": sample.scores["citation_accuracy"],
                "citation_count": sample.citation_count,
                "vector_trace_id": sample.trace_id,
            }

        async with self._client() as client:
            experiment_id = experiment.experiment_id
            if experiment_id is None:
                experiments = await client.experiments.list(dataset_id=experiment.dataset_id)
                existing = next((item for item in experiments if item["name"] == name), None)
                if existing is None:
                    existing = await client.experiments.create(
                        dataset_id=experiment.dataset_id,
                        dataset_version_id=experiment.dataset_version_id,
                        experiment_name=name,
                    )
                experiment_id = existing["id"]
                experiment.experiment_id = experiment_id
                async with self._platform.sessions.begin() as session:
                    await fenced(session, lease)
                    row = await session.get(VectorEvalRun, (run_id, lease.user_id))
                    assert row is not None
                    row.phoenix = experiment.model_dump()
            await client.experiments.resume_experiment(
                experiment_id=experiment_id,
                task=task,
                evaluators={"passed": _passed, "citation_accuracy": _citation_accuracy},
                print_summary=False,
                concurrency=1,
                timeout=self._platform.settings.agent_turn_timeout_seconds + 30,
                retries=0,
            )
            result = await client.experiments.get_experiment(experiment_id=experiment_id)
        runs = result["task_runs"]
        if len(runs) != expected_count or any(
            run.get("error") or run["output"] is None for run in runs
        ):
            raise VectorError(
                "phoenix_experiment_incomplete", "Phoenix experiment is incomplete", 502
            )
        if len(result["evaluation_runs"]) < 2 * expected_count or any(
            item.error for item in result["evaluation_runs"]
        ):
            raise VectorError(
                "phoenix_evaluation_incomplete", "Phoenix evaluators are incomplete", 502
            )
        passed_count = sum(run["output"]["passed"] is True for run in runs)
        async with self._platform.sessions.begin() as session:
            job = await fenced(session, lease)
            row = await session.get(VectorEvalRun, (run_id, lease.user_id))
            assert row is not None
            row.status = "succeeded"
            row.passed_count = passed_count
            row.finished_at = await session.scalar(select(func.clock_timestamp()))
            await finish(session, job)
