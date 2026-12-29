"""Runs one leased task through the pipeline stages."""

import asyncio
import logging
import time
from pathlib import Path

from coordinator.gate_models import RepoAssignment
from coordinator.models import DeskJob, ListingJob, LookJob, ReviewInput, Stage, Task, Verdict
from coordinator.prompting import NO_VERDICT, build_prompt, judge, verdict_question
from coordinator.role_models import is_cloud_model
from coordinator.usage import Completion

from . import baseline, desk, listing, live_report, lookups, planning_looks, replies, tests_first, tools, workspace
from .client import CoordinatorClient, CoordinatorError
from .config import WorkerSettings
from .crew import Crew
from .jobs import Job, Jobs
from .outbox import Outbox
from .paths import repo_folders
from .repo_task import CannotStart, NotVerified, RepoTask, keep_rejected
from .review import work_under_review
from .runner import PromptTooLong, Runner, TransientRunnerError
from .saved_answers import Answers, key
from .schemas import LeaseLost, TaskPayload, TaskResult
from .uploads import DEFAULT_ROLE, upload_result

log = logging.getLogger(__name__)

# Leases given up on model outages before one counts as a failed attempt.
TRANSIENT_ROUNDS = 3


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
        self.answers = Answers(jobs, settings.output_dir / "answers")
        self._outages: dict[str, int] = {}
        self.looks = lookups.Kept()
        self.tools = tools.load(settings.tools_file)
        self.crew = Crew(self, settings.crew_file)

    def choose_model(self, payload: TaskPayload, specialist: str | None = None) -> str:
        """The task's model, else the crew's for this work, else this PC's default. The
        coordinator cannot check the last two."""
        model = payload.model or specialist or self.settings.default_model
        if is_cloud_model(model):
            raise ValueError("Ollama's -cloud models do not run on this PC")
        self.active_model = model
        return model

    async def _generate(self, job: Job, prompt: str, model: str, check=None, **options) -> str:
        check = check or (lambda: self.jobs.check(job))
        attempts = self.settings.generate_attempts
        for attempt in range(1, attempts + 1):
            check()
            live = live_report.start(self.client, self.runner, job)
            try:
                return await self.runner.generate(prompt, model, check, **options)
            except TransientRunnerError as exc:
                if attempt == attempts:
                    raise
                log.warning("task %s: model attempt %d failed: %s", job.task_id, attempt, exc)
                await asyncio.sleep(self.settings.generate_retry_seconds * 2 ** (attempt - 1))
            finally:
                if live:
                    live.cancel()

    async def _answer(self, job: Job, task: Task, prompt: str, model: str, *question,
                      options: dict | None = None) -> str:
        """_generate, but an answer survives a lost connection. question: what must be unchanged."""
        return await self.answers.get(job, key(task.failures, model, *question),
                                      lambda check: self._generate(job, prompt, model, check, **(options or {})))

    async def _advance(self, job: Job, stage: Stage) -> None:
        self.jobs.check(job)
        await self.client.advance(job.task_id, job.lease_id, stage)

    async def _report_usage(self, job: Job, response: str) -> None:
        """Best effort: an older coordinator answers 404, and the job carries on."""
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        try:
            await self.client.report_usage(job.task_id, job.lease_id, usage)
        except CoordinatorError as exc:  # LeaseLost still propagates and stops the job.
            log.info("task %s: usage not reported (%s)", job.task_id, exc)

    async def _deliver(self, job: Job, task: Task, model: str, prompt: str, response: str,
                       verdict: Verdict, reason: str, steps: list[str] | None = None) -> tuple[Verdict, str]:
        """Save the result here and upload it. An upload problem turns PASS into WARN."""
        result = TaskResult(task_id=task.task_id, topic=task.topic, model=model,
                            prompt=prompt, response=response, completed_at=time.time(), steps=steps or [])
        path = await asyncio.to_thread(_save, self.settings.output_dir, result)
        log.info("task %s: output saved to %s", task.task_id, path)
        if not task.run_id:
            return verdict, reason
        # Before REACH: the upload needs the lease, which ends there.
        problem, retry_later = await upload_result(
            self.client, self.jobs, job, task, path, self.settings.upload_retry_seconds)
        if retry_later:
            self.outbox.add(task.task_id, task.run_id, task.role or DEFAULT_ROLE)
        if problem:
            reason = f"{reason}; " if reason else ""
            reason += f"output kept only on the worker ({problem})"
            verdict = Verdict.WARN if verdict == Verdict.PASS else verdict
        return verdict, reason

    def repo_names(self) -> list[str]:
        """Repos to offer when claiming. None unless this PC's owner allowed checks."""
        return repo_folders(self.settings.repos_root) if self.settings.allow_checks else []

    async def _repo_pipeline(self, job: Job, task: Task, repo: RepoAssignment) -> None:
        """Like _pipeline, but the result is a commit that passed the stop_hook checks."""
        if not self.settings.allow_checks or self.settings.repos_root is None:
            raise ValueError("this worker does not take repo tasks")
        await self._advance(job, Stage.ISOLATE)
        payload = TaskPayload.model_validate(task.payload)
        model = self.choose_model(payload)
        work = RepoTask(self.settings.repos_root, task, repo, payload, self.settings.context_tokens, self.settings.projects)
        response, steps = "", []

        async def write() -> tuple[str, str]:
            """Ask the model and commit its answer. Returns the commit and what it looked at first."""
            nonlocal response, model, steps
            ready = await self.crew.prepare(job, task, payload, work=work)
            tests = await tests_first.add(self, job, task, work, payload, ready)
            model, steps = ready.model, [*(["tests first: " + ready.model] if tests else []), *ready.steps]
            work.notes = ready.notes + (tests_first.NOTE.format(names=", ".join(tests)) if tests else "")
            prompt = build_prompt(await work.prompt(), payload.critique, False, "")
            # Not the whole prompt: it shows this branch, which the same answer may have changed.
            question = [payload.prompt, payload.critique, work.allowed, work.tree.base_sha]
            box = tools.ToolBox(self.tools, self.settings.tool_keys_by_id(), repo.tools)
            looks = self.looks.get(key(task.task_id, task.failures, model, *question),
                                   self.settings.context_tokens, prompt + box.offer())
            looks.offer = box.offer()

            async def ask(extra: str, asked: list) -> str:
                self.jobs.check(job)  # Lease and compute, before every round.
                return await self._answer(job, task, prompt + extra, model, *question,
                                          *([asked] if asked else []), options=ready.options)
            response = await lookups.converse(looks, work.tree, ask, PromptTooLong, box,
                                              lambda: self.jobs.check(job))
            work.shown |= looks.shown
            self.jobs.check(job)
            await self._report_usage(job, response)
            if getattr(response, "truncated", False):  # Its last file may be missing without a trace.
                raise NotVerified("your answer was cut off at the length limit, so nothing "
                                  "was applied; change fewer files or keep them shorter")
            if not response.strip():
                raise NotVerified(lookups.why_empty(response))
            return await work.write(response), looks.summary()

        try:
            await self.client.progress(job.task_id, job.lease_id, await work.prepare())
            if not payload.critique and task.failures == 0:  # A first try, before anything changes.
                await baseline.report(work, self.client, job)
                self.jobs.check(job)
            await self._advance(job, Stage.RUN)
            self.outbox.discard(task.task_id)
            if work.ready_as_is:
                head, looked = await work.merged(), ""
            else:
                head, looked = await write()
            await self._advance(job, Stage.GOVERN)
            results = await work.verify(head)
            self.jobs.check(job)
            outcome = await self.client.gate(job.task_id, job.lease_id, head, results,
                                             work.changed)
            if not outcome.passed:
                log.info("task %s: checks failed on attempt %d", task.task_id, outcome.attempt)
                return  # The coordinator ended this attempt.
            verified = await work.finish(head, results, looked)
            # Only now does anything reach the coordinator for a reviewer to read.
            verdict, reason = await self._deliver(job, task, model, payload.prompt, verified,
                                                  Verdict.PASS, "stop_hook checks passed", steps)
            await self.client.verdict(job.task_id, job.lease_id, verdict, reason)
            for stage in (Stage.TRACE, Stage.REACH):
                await self._advance(job, stage)
        except CannotStart as exc:
            self.jobs.check(job)
            await self.client.verdict(job.task_id, job.lease_id, Verdict.BLOCK, str(exc))
        except NotVerified as exc:
            # Kept on this PC only: it may quote a private repo.
            await asyncio.to_thread(keep_rejected, self.settings.output_dir, task, response)
            self.jobs.check(job)
            await self.client.verdict(job.task_id, job.lease_id, Verdict.FAIL, str(exc), str(exc))
        finally:
            await work.close()

    async def _pipeline(self, job: Job, task: Task, source: ReviewInput | None) -> None:
        if task.stage != Stage.FAN_OUT:
            raise ValueError(f"claimed task starts at {task.stage}, expected FAN_OUT")
        await self._advance(job, Stage.ISOLATE)
        payload = TaskPayload.model_validate(task.payload)
        self.choose_model(payload)  # Refused before the stage moves on.

        await self._advance(job, Stage.RUN)
        self.outbox.discard(task.task_id)  # This attempt replaces any unsent result.
        work = ""
        if payload.review:
            work = await work_under_review(self.client, task, job.lease_id, source,
                                           self.settings.output_dir)
        ready = await self.crew.prepare(job, task, payload, material=len(work))
        model = ready.model
        prompt = build_prompt(payload.prompt, payload.critique, payload.review, work)
        # The advice is no part of the question: written again, it would not be word for word the same.
        response = await self._answer(job, task, build_prompt(payload.prompt + ready.notes, payload.critique,
                                                              payload.review, work), model, prompt,
                                      options=ready.options)

        self.jobs.check(job)
        await self._report_usage(job, response)  # Now, so the rate is fresh.
        truncated = getattr(response, "truncated", False)
        judged = judge(response, payload.review, truncated)
        if judged[1] == NO_VERDICT:  # Ask once for the missing line before stopping the run.
            line = await self._answer(job, task, verdict_question(response), model,
                                      verdict_question(response),
                                      options={"think": False} if "think" in ready.options else None)
            response = Completion(f"{response}\n\n{line}", getattr(response, "usage", None))
            judged = judge(response, True)
        # A review that was cut off or never gave a verdict says nothing about the work.
        unusable = judged[1] == NO_VERDICT or (truncated and "cut off" in judged[1])
        self.jobs.check(job)
        verdict, reason = await self._deliver(job, task, model, payload.prompt, response, *judged, ready.steps)

        await self._advance(job, Stage.GOVERN)
        self.jobs.check(job)
        # Only a real review answer can send the parent back.
        critique = response if (payload.review and not unusable
                                and verdict in (Verdict.FAIL, Verdict.BLOCK)) else ""
        await self.client.verdict(job.task_id, job.lease_id, verdict, reason, critique)
        if verdict in (Verdict.FAIL, Verdict.BLOCK):
            return  # The coordinator has ended this attempt.
        # No work of their own yet; the coordinator marks the task done at REACH.
        for stage in (Stage.TRACE, Stage.REACH):
            await self._advance(job, stage)

    async def run(self, job: Job, task: Task,
                  review_input: ReviewInput | None = None,
                  repo: RepoAssignment | None = None, schematic_reply: bool = False,
                  names: ListingJob | None = None, look: LookJob | None = None,
                  errand: DeskJob | None = None) -> None:
        self.answers.keep_only(task.task_id)
        try:
            if schematic_reply:
                await replies.run(self, job, task)
            elif names is not None:
                await listing.run(self, job, names)
            elif look is not None:
                await planning_looks.run(self, job, look)
            elif errand is not None:
                await (workspace if errand.kind in workspace.KINDS else desk).run(self, job, errand)
            elif repo is not None:
                await self._repo_pipeline(job, task, repo)
            else:
                await self._pipeline(job, task, review_input)
            log.info("task %s: finished", task.task_id)
            self._outages.pop(task.task_id, None)
            self.answers.discard(task.task_id)
        except asyncio.CancelledError:
            # Taken away or switched off, or done while a heartbeat was on its way. Only a lost
            # connection keeps the answer.
            if not job.lost_contact:
                self.answers.discard(task.task_id)
                self.looks.clear()
                self.crew.clear()
            raise
        except LeaseLost as exc:
            log.warning("task %s: stopped (%s)", task.task_id, exc)
        except CoordinatorError as exc:
            # Not the task's fault. Dropping the job ends renewal, so it requeues.
            log.warning("task %s: abandoned (%s)", task.task_id, exc)
        except TransientRunnerError as exc:
            rounds = self._outages[task.task_id] = self._outages.get(task.task_id, 0) + 1
            if rounds < TRANSIENT_ROUNDS:
                # Not renewed, so the lease lapses and it requeues with no failure.
                log.warning("task %s: not ready, releasing (%s)", task.task_id, exc)
            else:
                self._outages.pop(task.task_id)
                await self._report_failure(job, f"gave up after {rounds} releases: {exc}")
        except Exception as exc:  # CancelledError is not an Exception and propagates.
            log.exception("task %s: failed", task.task_id)
            await self._report_failure(job, f"{type(exc).__name__}: {exc}")
        finally:
            self.jobs.remove(job.lease_id)

    async def _report_failure(self, job: Job, reason: str) -> None:
        try:
            self.jobs.check(job)
            await self.client.fail(job.task_id, job.lease_id, reason)
            self.answers.discard(job.task_id)
        except (LeaseLost, CoordinatorError) as exc:
            log.warning("task %s: could not report failure (%s)", job.task_id, exc)
