"""The real coordinator and the real worker in this one process, with a database and repos of their own.

Nothing is imitated, so the comparison measures what the app would do: lookups, checks, retries and
reviews. No port is opened, and the owner's coordinator, database, repos and keys are never touched.
Compute is switched on here because the PC's owner started this command; Ctrl+C ends it.
"""

import asyncio
import contextlib
import secrets
import shutil
import tempfile
import time
from pathlib import Path

import httpx
from pydantic import BaseModel

from coordinator.config import Settings
from coordinator.gate_models import CheckSpec
from coordinator.main import create_app
from worker_node import checks
from worker_node.agent import Agent
from worker_node.config import WorkerSettings
from worker_node.gitops import git

from .tasks import Sample

ROLES = ["developer", "tester", "contrarian"]
RETRIES = 2
POLICY = {"checks": [{"name": "pytest", "timeout_seconds": 60}]}
_AUTHOR = ("-c", "user.name=compare", "-c", "user.email=compare@localhost")


class Result(BaseModel):
    outcome: str  # solved, wrong (finished, but the hidden check fails) or stopped (it gave up).
    attempts: int
    seconds: float
    note: str = ""


class _Folder:
    """The final files with the hidden check instead of any other test, as checks.run_check wants them."""

    def __init__(self, path: Path):
        self.path = self.main = path

    def tracked(self) -> list[str]:
        return []

    def head(self) -> str:
        return ""


async def hidden_check(files: dict[str, str], hidden: str) -> bool:
    with tempfile.TemporaryDirectory(prefix="compare-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        for name, text in {**files, "tests/test_hidden.py": hidden}.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        done = await checks.run_check(CheckSpec(name="pytest", timeout_seconds=60), _Folder(root), "")
        return done.status == "passed"


def _files_at(repo: Path, sha: str) -> dict[str, str]:
    """Without tests: what the models tested themselves must not decide."""
    names = git(repo, "ls-tree", "-r", "-z", "--name-only", sha).split("\0")
    return {n: git(repo, "show", f"{sha}:{n}") for n in names
            if n.endswith(".py") and not n.startswith("tests/") and not n.rsplit("/", 1)[-1].startswith("test_")}


def _make_repo(folder: Path, sample: Sample) -> None:
    for name, text in sample.files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, *_AUTHOR, "commit", "-q", "-m", "start")


def _short(critique: str | None) -> str:
    """Why the last attempt was sent back, for one cell of a table."""
    lines = [line.strip() for line in (critique or "").splitlines() if line.strip()]
    said = next((line for line in lines if line.startswith("E ")), lines[0] if lines else "")
    return " ".join(said.replace("|", "/").split())[:100]


class Lab:
    def __init__(self, runner, model: str, crew_file: Path, context_tokens: int, reviews: bool, refused: Path,
                 minutes: float = 30):
        self._runner, self._model, self._crew, self._context = runner, model, crew_file, context_tokens
        self._reviews, self._refused, self._minutes = reviews, refused, minutes

    async def __aenter__(self) -> "Lab":
        self._folder = Path(tempfile.mkdtemp(prefix="compare-lab-"))
        self.repos = self._folder / "repos"
        self.repos.mkdir()
        worker, operator = secrets.token_hex(16), secrets.token_hex(16)
        app = create_app(Settings(worker_auth_token=worker, dashboard_auth_token=operator),
                         db_path=self._folder / "state.db", runs_root=self._folder / "runs")

        def connect(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lab", timeout=60,
                                     headers={"Authorization": f"Bearer {token}"})
        self._http = connect(operator)
        self._agent = Agent(WorkerSettings(
            coordinator_url="http://lab", worker_auth_token=worker, node_id="pc", default_model=self._model,
            context_tokens=self._context, crew_file=self._crew, repos_root=self.repos, allow_checks=True,
            output_dir=self._folder / "output", idle_poll_seconds=0.2, heartbeat_seconds=5), self._runner)
        await self._agent.client.aclose()
        self._agent.client._http = connect(worker)
        self._life = app.router.lifespan_context(app)
        await self._life.__aenter__()
        self._work = asyncio.create_task(self._agent.run())
        while not self._agent._registered:
            if self._work.done():
                self._work.result()
            await asyncio.sleep(0.05)
        await self._ask("PATCH", "/nodes/pc/roles", {"roles": ROLES})
        await self._ask("POST", "/nodes/pc/compute", {"enabled": True})
        while not self._agent.jobs.compute_enabled:  # Its next heartbeat; not to be counted as the first task's time.
            await asyncio.sleep(0.05)
        return self

    async def __aexit__(self, *_) -> None:
        self._work.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._work
        await self._life.__aexit__(None, None, None)
        await self._http.aclose()
        await asyncio.to_thread(shutil.rmtree, self._folder, ignore_errors=True)  # Its own temporary folder.

    async def _ask(self, method: str, path: str, body: dict | None = None):
        reply = await self._http.request(method, path, json=body)
        if reply.is_error:
            raise RuntimeError(f"{method} {path}: {reply.status_code} {reply.text[:300]}")
        return reply.json() if reply.content else None

    def _keep_refused(self, task_id: str, label: str) -> None:
        """Answers that could not be used, next to the results: the lab's own folder is removed."""
        for file in sorted((self._folder / "output" / "rejected").glob(f"{task_id}-attempt-*.txt")):
            self._refused.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, self._refused / f"{label}-{file.stem.removeprefix(task_id + '-')}.txt")

    async def solve(self, sample: Sample, label: str) -> Result:
        name = f"{sample.name}-{secrets.token_hex(3)}"
        _make_repo(self.repos / name, sample)
        repo = await self._ask("POST", "/repos", {"name": name, "root_path": name})
        started = time.monotonic()
        run = (await self._ask("POST", "/runs", {
            "topic": sample.prompt, "repo_id": repo["repo_id"], "stop_hook_policy": POLICY, "max_retries": RETRIES,
            "chain_reviews": self._reviews}))["run_id"]
        note = ""
        while (found := await self._ask("GET", f"/runs/{run}"))["stage"] != "BLOCKED" and found["status"] != "completed":
            if self._work.done():
                raise RuntimeError("the worker stopped")
            if time.monotonic() - started > self._minutes * 60:
                await self._ask("POST", "/runs/remove", {"run_ids": [run]})
                note = f"no result after {self._minutes:g} minutes"
                break
            await asyncio.sleep(0.5)
        seconds = time.monotonic() - started
        writer = next(t for t in found["tasks"] if t["role"] == "developer")
        attempts = writer["attempt"]
        await asyncio.to_thread(self._keep_refused, writer["task_id"], label)
        passed = [g["head_sha"] for g in await self._ask("GET", f"/runs/{run}/gates") if g["status"] == "passed"]
        good = bool(passed) and await hidden_check(
            await asyncio.to_thread(_files_at, self.repos / name, passed[-1]), sample.hidden)
        if found["status"] != "completed":
            return Result(outcome="stopped", attempts=attempts, seconds=seconds,
                          note=note or ("its last change was right" if good else _short(writer["payload"].get("critique"))))
        return Result(outcome="solved" if good else "wrong", attempts=attempts, seconds=seconds)
