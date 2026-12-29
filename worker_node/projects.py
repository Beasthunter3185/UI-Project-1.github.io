"""How a repo's own install and test commands run on this PC ("project:test" in a policy).

The commands are written by the PC's owner in Agent Worker, step 10; the coordinator and the models know only the names of the
checks. A check never runs in the worktree: the files of exactly one commit are written to the project's place, a folder that
keeps only what was installed there. The place is either in this Windows account ("here", for code you trust) or in a separate
Linux box (box.py, "apart"). Nothing is installed by a task.
"""

import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from coordinator.gate_models import PROJECT, CheckResult

from . import box, project_files, proc, test_output
from .checks import CheckUnavailable, clean, environment
from .gitops import commit_of
from .paths import repo_folders

FOLDER = ".agent-projects"  # Under WORKER_REPOS_ROOT; the leading dot keeps it off the repo list.
INSTALL_SECONDS, WAIT_SECONDS = 1800, 900
Command = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\r\n\x00]+$")]
Name = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,23}$")]
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
# What mocha, pytest, jest, vitest, cargo, node and go print when tests passed.
_COUNTS = [re.compile(p, re.M) for p in (r"(\d+) (?:passing|passed)\b", r"^\S?\s*pass (\d+)$", r"^ok\s+\S+\s+[\d.(]")]


def _names_a_file(command: str) -> str:
    if "{file}" not in command:
        raise ValueError("write {file} where the test file's path goes")
    return command


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OwnCheck(_Strict):
    command: Command
    minutes: int = Field(default=10, ge=1, le=60)
    tests: bool = True  # It runs tests: a run in which none passed is an error, not a pass.


class Project(_Strict):
    where: Literal["here", "apart"] = "apart"
    install: list[Command] = Field(default_factory=list, max_length=6)
    keep: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,60}$")]] = Field(default_factory=lambda: ["node_modules", ".venv"], max_length=10)
    checks: dict[Name, OwnCheck] = Field(min_length=1, max_length=4)
    # Runs one test file alone; {file} stands for its path. Needed to show a bug with a new test (bug_test.py).
    one: Annotated[Command, AfterValidator(_names_a_file)] | None = None


def parse(text: str | None) -> dict[str, Project]:
    """The setting: a JSON object {repo folder: Project}."""
    return {name: Project.model_validate(p) for name, p in json.loads(text or "{}").items()}


def passed_tests(output: str) -> int:
    """How many tests a run says it passed, over all its summaries. 0: none, or no summary that is known."""
    found = [m for pattern in _COUNTS for m in pattern.finditer(_COLOUR.sub("", output))]
    return sum(int(m[1]) if m.re.groups else 1 for m in found)


def slug(repo: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-")[:40] + "-" + hashlib.sha256(repo.encode()).hexdigest()[:8]


class Place:
    """One project's place on this PC, and what is known about it."""

    def __init__(self, repos_root: Path, repo: str, project: Project):
        self.project, self.main = project, repos_root / repo
        self.name, root = slug(repo), repos_root / FOLDER
        self.folder, self._state, self._lock = root / self.name, root / f"{self.name}.json", root / f"{self.name}.lock"

    # --- what is known ---
    def state(self) -> dict:
        try:
            return json.loads(self._state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, state: dict) -> None:
        self._state.parent.mkdir(parents=True, exist_ok=True)
        temp = self._state.with_suffix(".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        temp.replace(self._state)

    def _setup(self) -> dict:
        return {"where": self.project.where, "install": self.project.install, "keep": self.project.keep}

    @property
    def ready(self) -> bool:
        return self.state().get("setup") == self._setup()

    @asynccontextmanager
    async def _alone(self):
        """The panel installs in another process than the worker checks in."""
        self._lock.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock, "a+b") as file:
            for _ in range(WAIT_SECONDS):
                if _try_lock(file):
                    break
                await asyncio.sleep(1)
            else:
                raise CheckUnavailable("this project is still being installed or checked")
            try:
                yield
            finally:
                _unlock(file)

    # --- running ---
    async def _fill(self, head: str) -> None:
        files = await asyncio.to_thread(project_files.read, self.main, head)
        if self.project.where == "apart":
            await asyncio.to_thread(box.put, self.name, self.project.keep, files)
        else:
            await asyncio.to_thread(project_files.write, self.folder, self.project.keep, files)

    async def _run(self, commands: list[str], seconds: float, tail: bytearray | None = None) -> proc.Finished:
        """One after the other, up to the first that fails."""
        if self.project.where == "apart":
            return await box.run(self.name, commands, seconds, tail)
        done = proc.Finished(0, 0.0, "")
        with tempfile.TemporaryDirectory(prefix="agent-check-", ignore_cleanup_errors=True) as home:
            for command in commands:
                ran = await proc.run(argv(command, self.folder), self.folder, environment(Path(home)), max(0.1, seconds - done.seconds), tail)
                done = proc.Finished(ran.exit_code, done.seconds + ran.seconds, done.output + ran.output)
                if ran.exit_code != 0:
                    break
        return done

    async def install(self, tail: bytearray | None = None) -> str:
        """Pressed by the owner in the panel, never by a task. Returns the commit it was made for."""
        head = await asyncio.to_thread(commit_of, self.main, "HEAD")
        if head is None:
            raise CheckUnavailable("the repo has no commit yet")
        async with self._alone():
            self._state.unlink(missing_ok=True)
            await asyncio.to_thread(self.clear)
            await self._fill(head)
            done = await self._run(self.project.install, INSTALL_SECONDS, tail) if self.project.install else None
            if done and done.exit_code != 0:
                raise CheckUnavailable(("it took longer than 30 minutes" if done.exit_code is None else "installing failed") + ":\n" + clean(done.output)[-1500:])
            self.save({"setup": self._setup(), "at": time.time(), "lists": await asyncio.to_thread(project_files.lists, self.main, head), "tried": {}})
        return head

    def clear(self) -> None:
        """Empties the place. A setup that is not there any more has nothing to empty."""
        if self.project.where == "apart":
            box.drop(self.name)
        elif self.folder.is_dir():
            project_files.empty(self.folder, [])

    async def check(self, name: str, head: str, tail: bytearray | None = None, only: str | None = None) -> CheckResult:
        """only: one test file, run alone with the owner's command for that. Its name was checked in bug_test.spec_for."""
        own, code, seconds, output = self.project.checks.get(name), None, 0.0, ""

        def result(status: str) -> CheckResult:
            return CheckResult(name=PROJECT + name, status=status, exit_code=code, duration_seconds=round(seconds, 3), output=clean(output),
                               failing=test_output.failures(output) if status == "failed" else None)

        try:
            if only:
                if not self.project.one:
                    raise CheckUnavailable("this PC has no command that runs one test file of this project")
                own = OwnCheck(command=self.project.one.replace("{file}", only))
            if own is None:
                raise CheckUnavailable(f"this PC has no check named {name} for this project")
            if not self.ready:
                raise CheckUnavailable("this project is not installed on this PC; its owner does that in Agent Worker, step 10")
            async with self._alone():
                await self._fill(head)
                done = await self._run([own.command], own.minutes * 60, tail)
        except (CheckUnavailable, box.NoBox, project_files.Unusable, ValueError) as exc:
            output = str(exc)
            return result("error")
        code, seconds, output = done.exit_code, done.seconds, _COLOUR.sub("", done.output)
        if code is None:
            output += f"\nstopped after {own.minutes} minutes"
            return result("timeout")
        if await asyncio.to_thread(project_files.lists, self.main, head) != self.state().get("lists"):
            output += "\nNote: the list of packages differs from what is installed on this PC. Nothing new is installed by a task."
        if code:
            return result("failed")
        if own.tests and not passed_tests(output):
            output += "\nno test ran, or the output does not say how many passed, so this is not a pass"
            return result("error")
        return result("passed")


def _try_lock(file) -> bool:
    file.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(file) -> None:
    file.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_UN)


def argv(command: str, folder: Path) -> list[str]:
    """No shell. A program with a slash in it, such as .venv/Scripts/python, is one of the project's own."""
    parts = [p.strip('"') for p in shlex.split(command, posix=False)] if os.name == "nt" else shlex.split(command)
    if not parts:
        raise CheckUnavailable("the command is empty")
    own = re.search(r"[\\/]", parts[0]) and not Path(parts[0]).is_absolute()
    program = shutil.which(str(folder / parts[0]) if own else parts[0])
    if program is None:
        raise CheckUnavailable(f"the program {parts[0]} was not found on this PC")
    return [program, *parts[1:]]


async def run_check(setting: str | None, name: str, tree, head: str, only: str | None = None) -> CheckResult:
    """For checks.run_check: a check named project:<name>."""
    project, own = parse(setting).get(tree.main.name), name.removeprefix(PROJECT)
    if project is None:
        return CheckResult(name=name, status="error", duration_seconds=0, output="this PC's owner has not set up this project (Agent Worker, step 10)")
    return await Place(tree.main.parent, tree.main.name, project).check(own, head, only=only)


def is_apart(setting: str | None, repo: str) -> bool:
    """Nothing of this repo may run in the owner's own account."""
    project = parse(setting).get(repo)
    return project is not None and project.where == "apart"


def public(setting: str | None, repos_root: Path | None) -> dict[str, dict]:
    """What the coordinator learns: names of checks, never a command."""
    there = set(repo_folders(repos_root))
    return {repo: {"checks": list(p.checks) if Place(repos_root, repo, p).ready else [], "apart": p.where == "apart", "one": p.one is not None}
            for repo, p in parse(setting).items() if repo in there}
