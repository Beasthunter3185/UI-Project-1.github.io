"""Runs one leased task through the pipeline stages."""

import asyncio
import logging
import re
import time
from pathlib import Path

from coordinator.models import Stage, Task, Verdict

from .client import CoordinatorClient, CoordinatorError
from .config import WorkerSettings
from .jobs import Job, Jobs
from .outbox import Outbox
from .runner import Runner, TransientRunnerError
from .schemas import LeaseLost, TaskPayload, TaskResult
from .uploads import DEFAULT_ROLE, upload_result

log = logging.getLogger(__name__)

_REVIEW_PROMPT = "\n\nEnd with one line: VERDICT: PASS, WARN, FAIL or BLOCK."
# Leases given up on model outages before one counts as a failed attempt.
TRANSIENT_ROUNDS = 3
_VERDICT_LINE = re.compile(r"[*_ ]*VERDICT\s*:\s*(PASS|WARN|FAIL|BLOCK)[*_. ]*", re.I)


def judge(response: str, review: bool) -> tuple[Verdict, str]:
    """An empty answer fails. A review takes the verdict from its last line."""
    if not response.strip():
        return Verdict.FAIL, "model returned an empty response"
    if not review:
        return Verdict.PASS, ""
    found = _VERDICT_LINE.fullmatch(response.strip().splitlines()[-1].strip())
    if found is None:
        return Verdict.WARN, "review gave no verdict line"
    return Verdict(found[1].upper()), "verdict given by the reviewing model"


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
        self.active_model = settings.default_model  # Reported with each heartbeat.
        self.outbox = Outbox(client, jobs, settings.output_dir)
        self._outages: dict[str, int] = {}

    async def _generate(self, job: Job, prompt: str, model: str) -> str:
        attempts = self.settings.generate_attempts
        for attempt in range(1, attempts + 1):
            self.jobs.check(job)
            try:
                return await self.runner.generate(prompt, model, lambda: self.jobs.check(job))
            except TransientRunnerError as exc:
                if attempt == attempts:
                    raise
                log.warning("task %s: model attempt %d failed: %s", job.task_id, attempt, exc)
                await asyncio.sleep(self.settings.generate_retry_seconds * 2 ** (attempt - 1))

    def _prompt(self, task: Task, payload: TaskPayload) -> str:
        prompt = payload.prompt
        if payload.critique:
            prompt += ("\n\nA reviewer rejected the previous answer. Address this:\n"
                       + payload.critique)
        if payload.review:
            prompt += self._work_under_review(task) + _REVIEW_PROMPT
        return prompt

    def _work_under_review(self, task: Task) -> str:
        """The parent's answer, if this PC produced it."""
        parent = task.parent_task_id or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", parent):  # Used as a file name.
            return ""
        try:
            text = (self.settings.output_dir / f"{parent}.json").read_text(encoding="utf-8")
            return "\n\nWork to review:\n" + TaskResult.model_validate_json(text).response
        except (OSError, ValueError) as exc:
            log.warning("task %s: parent output unavailable: %s", task.task_id, exc)
            return ""

    async def _advance(self, job: Job, stage: Stage) -> None:
        self.jobs.check(job)
        await self.client.advance(job.task_id, job.lease_id, stage)

    async def _pipeline(self, job: Job, task: Task) -> None:
        if task.stage != Stage.FAN_OUT:
            raise ValueError(f"claimed task starts at {task.stage}, expected FAN_OUT")
        await self._advance(job, Stage.ISOLATE)
        payload = TaskPayload.model_validate(task.payload)
        model = self.active_model = payload.model or self.settings.default_model

        await self._advance(job, Stage.RUN)
        self.outbox.discard(task.task_id)  # This attempt replaces any unsent result.
        response = await self._generate(job, self._prompt(task, payload), model)

        self.jobs.check(job)
        result = TaskResult(task_id=task.task_id, topic=task.topic, model=model,
                            prompt=payload.prompt, response=response, completed_at=time.time())
        path = await asyncio.to_thread(_save, self.settings.output_dir, result)
        log.info("task %s: output saved to %s", task.task_id, path)

        verdict, reason = judge(response, payload.review)
        if task.run_id:
            # Before REACH: the upload needs the lease, which ends there.
            problem, retry_later = await upload_result(
                self.client, self.jobs, job, task, path, self.settings.upload_retry_seconds)
            if retry_later:
                self.outbox.add(task.task_id, task.run_id, task.role or DEFAULT_ROLE)
            if problem:
                reason = f"{reason}; " if reason else ""
                reason += f"output kept only on the worker ({problem})"
                if verdict == Verdict.PASS:
                    verdict = Verdict.WARN

        await self._advance(job, Stage.GOVERN)
        self.jobs.check(job)
        # Only a real review answer can send the parent back.
        critique = response if payload.review and verdict in (Verdict.FAIL, Verdict.BLOCK) else ""
        await self.client.verdict(job.task_id, job.lease_id, verdict, reason, critique)
        if verdict in (Verdict.FAIL, Verdict.BLOCK):
            return  # The coordinator has ended this attempt.
        # No work of their own yet; the coordinator marks the task done at REACH.
        for stage in (Stage.TRACE, Stage.REACH):
            await self._advance(job, stage)

    async def run(self, job: Job, task: Task) -> None:
        try:
            await self._pipeline(job, task)
            log.info("task %s: finished", task.task_id)
            self._outages.pop(task.task_id, None)
        except LeaseLost as exc:
            log.warning("task %s: stopped (%s)", task.task_id, exc)
        except CoordinatorError as exc:
            # Not the task's fault. Dropping the job ends renewal, so it requeues.
            log.warning("task %s: abandoned (%s)", task.task_id, exc)
        except TransientRunnerError as exc:
            rounds = self._outages[task.task_id] = self._outages.get(task.task_id, 0) + 1
            if rounds < TRANSIENT_ROUNDS:
                # Not renewed, so the lease lapses and it requeues with no failure.
                log.warning("task %s: model unavailable, releasing (%s)", task.task_id, exc)
            else:
                self._outages.pop(task.task_id)
                await self._report_failure(job, f"model unavailable {rounds} times: {exc}")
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
