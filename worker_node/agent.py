"""The daemon's loops: registration, heartbeat, lease watchdog and task claiming."""

import asyncio
import logging
import time

from . import load
from .apps import parse as parse_apps
from .client import AuthError, CoordinatorClient, CoordinatorError, UnknownNode
from .config import WorkerSettings
from .executor import Executor
from .jobs import Jobs
from .keep_awake import KeepAwake
from .paths import repo_folders
from .profiler import build_profile
from .projects import public as public_projects
from .runner import Runner, RunnerError
from .schemas import LeaseLost

log = logging.getLogger(__name__)


class Agent:
    def __init__(self, settings: WorkerSettings, runner: Runner):
        self.settings, self.runner = settings, runner
        self.client = CoordinatorClient(
            str(settings.coordinator_url),
            settings.worker_auth_token.get_secret_value(), settings.node_id)
        self.jobs = Jobs(settings.lease_ttl_seconds)
        self.executor = Executor(self.client, self.jobs, runner, settings)
        self._hardware: dict = {}
        self._registered = False
        self._awake = KeepAwake()
        self._without_model = False
        self.load, self._accepts = None, []  # load.py; what the coordinator's version understands.

    def _capabilities(self) -> dict:
        sizes = [gpu["vram_mb"] for gpu in self._hardware.get("gpus", [])]
        return {"active_model": self.executor.active_model,
                "backend": self.settings.backend,
                "vram_mb": max(sizes, default=None)}

    async def _measure(self) -> None:
        """Best effort: a PC that cannot be measured works as if it were idle."""
        try:
            memory = getattr(self.runner, "memory", None)
            used, size = await memory(self.settings.default_model) if memory else (0, None)
            self.load = await asyncio.to_thread(load.measure, self._capabilities()["vram_mb"],
                                                used + self.settings.voice_mb,
                                                self.settings.output_dir)
            self.load.waiting = load.waiting(self.load, self.settings, size)
            check = getattr(self.runner, "list_models", None)
            try:  # A PC whose Ollama is closed must say so, not look ready.
                if check:
                    await check()
            except RunnerError:
                self.load.waiting = "Ollama isn't running"
        except Exception as exc:
            log.debug("load not measured: %s", type(exc).__name__)

    async def register(self) -> None:
        """Retry until registered. Registration always leaves compute OFF."""
        self.jobs.compute_enabled = False
        self.jobs.cancel_all("registering")
        profile = await build_profile(self.runner)
        profile.tools = [t.public() for t in self.executor.tools]
        profile.context_tokens = self.settings.context_tokens
        profile.folders, profile.repos = list(self.settings.folders_by_name()), self.executor.repo_names()
        profile.apps = [name for name in parse_apps(self.settings.apps) if name in repo_folders(self.settings.repos_root)] if self.settings.repos_root else []
        profile.projects = await asyncio.to_thread(public_projects, self.settings.projects, self.settings.repos_root)
        self._hardware = profile.model_dump(mode="json")
        delay = 1.0
        while True:
            try:
                node = await self.client.register(self._hardware, **self._capabilities())
                break
            except AuthError:
                raise
            except (CoordinatorError, LeaseLost) as exc:
                log.warning("registration failed, retrying in %.0fs: %s", delay, exc)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        if node.compute_enabled:
            raise RuntimeError("coordinator registered this node with compute ON")
        self._registered = True
        log.info("registered as %s with compute OFF; switch it on from the dashboard",
                 node.node_id)

    async def _heartbeat_loop(self) -> None:
        while True:
            sent_ids, sent_at = self.jobs.lease_ids(), time.monotonic()
            was_enabled = self.jobs.compute_enabled
            try:
                extra = {"load": self.load} if self.load and "load" in self._accepts else {}
                reply = await self.client.heartbeat(sent_ids, **self._capabilities(), **extra)
                self._accepts = reply.accepts
                self.jobs.apply_heartbeat(sent_ids, sent_at, reply)
                if reply.compute_enabled != was_enabled:
                    log.info("compute is now %s", "ON" if reply.compute_enabled else "OFF")
            except AuthError:
                raise
            except UnknownNode:
                await self.register()
            except (CoordinatorError, LeaseLost) as exc:
                # Jobs keep running only until their local deadline.
                log.warning("heartbeat failed: %s", exc)
            await self._measure()  # After the heartbeat, so it can never make one late.
            elapsed = time.monotonic() - sent_at
            await asyncio.sleep(max(0, self.settings.heartbeat_seconds - elapsed))

    async def _watchdog_loop(self) -> None:
        # Enforces the TTL even while a heartbeat or model call is hanging.
        while True:
            self.jobs.expire()
            self.executor.answers.expire()
            self._awake.set(self.jobs.compute_enabled)
            await asyncio.sleep(min(1.0, self.settings.lease_ttl_seconds / 10))

    async def _outbox_loop(self) -> None:
        # Its own loop, so a slow upload never delays a heartbeat.
        while True:
            await self.executor.outbox.sweep()
            await asyncio.sleep(self.settings.heartbeat_seconds)

    async def _claim_and_run(self) -> bool:
        """Run at most one task. Returns False if there was nothing to do."""
        if not self.jobs.compute_enabled or load.waiting(None, self.settings, None):
            return False
        without_model = bool(self.load and self.load.waiting)
        if not without_model:
            try:
                await self.runner.list_models()  # Don't take a task the backend can't serve.
            except RunnerError:
                if "without_model" not in self._accepts:
                    raise
                without_model = True
        if without_model and "without_model" not in self._accepts:
            return False
        if without_model != self._without_model:
            self._without_model = without_model
            log.info("the model can work again" if not without_model else "the model cannot run now (%s): only reading files and the assistant's steps",
                     *([self.load and self.load.waiting or "Ollama isn't running"] if without_model else []))
        sent_at = time.monotonic()
        claim = await self.client.claim(self.executor.repo_names(), **({"without_model": True} if without_model else {}))
        if claim.task is None or claim.lease is None:
            return False
        job = self.jobs.add(claim.lease.lease_id, claim.task.task_id, sent_at)
        job.runner_task = asyncio.create_task(self.executor.run(
            job, claim.task, claim.review_input, claim.repo, claim.schematic_reply,
            claim.listing, claim.look, claim.desk))
        # wait() returns normally if the job is cancelled, so this loop survives.
        await asyncio.wait([job.runner_task])
        return True

    async def _claim_loop(self) -> None:
        while True:
            worked = False
            try:
                worked = await self._claim_and_run()
            except AuthError:
                raise
            except LeaseLost:
                self.jobs.compute_enabled = False  # Coordinator says OFF.
            except (CoordinatorError, RunnerError) as exc:
                log.warning("cannot take work: %s", exc)
            if not worked:
                await asyncio.sleep(self.settings.idle_poll_seconds)

    async def run(self) -> None:
        try:
            await self.register()
            async with asyncio.TaskGroup() as group:
                group.create_task(self._heartbeat_loop())
                group.create_task(self._watchdog_loop())
                group.create_task(self._claim_loop())
                group.create_task(self._outbox_loop())
        finally:
            await self._shutdown()

    async def _shutdown(self) -> None:
        stopping = self.jobs.cancel_all("worker shutting down")
        self.executor.answers.stop()
        self._awake.set(False)
        if stopping:
            await asyncio.wait(stopping)
        if self._registered:
            try:
                # There is no release endpoint; registering again releases every
                # lease held by this node and leaves it OFF.
                await self.client.register(self._hardware, **self._capabilities())
                log.info("leases released")
            except (CoordinatorError, LeaseLost) as exc:
                log.warning("could not release leases, they will expire: %s", exc)
        await self.client.aclose()
        await self.runner.aclose()
