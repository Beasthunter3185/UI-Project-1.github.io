"""Runs one leased task through the pipeline stages."""

import asyncio
import logging
import time
from pathlib import Path

from coordinator.models import Stage, Task

from .client import CoordinatorClient, CoordinatorError
from .config import WorkerSettings
from .jobs import Job, Jobs
from .runner import Runner
from .schemas import LeaseLost, TaskPayload, TaskResult

log = logging.getLogger(__name__)


def _save(output_dir: Path, result: TaskResult) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{result.task_id}.json"
    partial = path.with_suffix(".tmp")
    partial.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    partial.replace(path)  # Atomic, so a result file is never half written.
    return path


class Executor:
    def __init__(self, client: CoordinatorClient, jobs: Jobs, runner: Runner,
                 settings: WorkerSettings):
        self.client, self.jobs, self.runner, self.settings = client, jobs, runner, settings

    async def _advance(self, job: Job, stage: Stage) -> None:
        self.jobs.check(job)
        await self.client.advance(job.task_id, job.lease_id, stage)

    async def _pipeline(self, job: Job, task: Task) -> None:
        if task.stage != Stage.FAN_OUT:
            raise ValueError(f"claimed task starts at {task.stage}, expected FAN_OUT")
        await self._advance(job, Stage.ISOLATE)
        payload = TaskPayload.model_validate(task.payload)
        model = payload.model or self.settings.default_model

        await self._advance(job, Stage.RUN)
        self.jobs.check(job)
        response = await self.runner.generate(
            payload.prompt, model, lambda: self.jobs.check(job))

        self.jobs.check(job)
        result = TaskResult(task_id=task.task_id, topic=task.topic, model=model,
                            prompt=payload.prompt, response=response, completed_at=time.time())
        path = await asyncio.to_thread(_save, self.settings.output_dir, result)
        log.info("task %s: output saved to %s", task.task_id, path)

        # No work of their own yet; the coordinator marks the task done at REACH.
        for stage in (Stage.GOVERN, Stage.TRACE, Stage.REACH):
            await self._advance(job, stage)

    async def run(self, job: Job, task: Task) -> None:
        try:
            await self._pipeline(job, task)
            log.info("task %s: done", task.task_id)
        except LeaseLost as exc:
            log.warning("task %s: stopped (%s)", task.task_id, exc)
        except CoordinatorError as exc:
            # Not the task's fault. Dropping the job ends renewal, so it requeues.
            log.warning("task %s: abandoned (%s)", task.task_id, exc)
        except Exception as exc:  # CancelledError is not an Exception and propagates.
            log.exception("task %s: failed", task.task_id)
            await self._report_failure(job, f"{type(exc).__name__}: {exc}")
        finally:
            self.jobs.remove(job.lease_id)

    async def _report_failure(self, job: Job, reason: str) -> None:
        try:
            self.jobs.check(job)
            await self.client.fail(job.task_id, job.lease_id, reason)
        except (LeaseLost, CoordinatorError) as exc:
            log.warning("task %s: could not report failure (%s)", job.task_id, exc)
