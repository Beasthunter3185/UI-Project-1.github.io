"""A task that changes files: worktree, edits, commit, stop_hook checks, verified diff."""

import asyncio
import logging
import re

from coordinator import file_scope
from coordinator.gate_models import CheckResult, RepoAssignment
from coordinator.loop_schema import DEFAULT_SUB_LOOP, ProgressReport
from coordinator.models import Stage, Task

from . import checks, context, edits
from .paths import UnsafePath, inside
from .schemas import TaskPayload
from .worktrees import Worktree

log = logging.getLogger(__name__)
MAX_LISTED, MAX_CONTEXT, MAX_DIFF = 400, 60_000, 100_000

FORMAT = """

Change the repository by returning complete files, each exactly like this:
=== FILE: path/from/the/repo/root.py ===
the whole new content of the file
=== END FILE ===
To delete a file, write one line: === DELETE: path/to/file ===
Return only files you change. You may replace a file only if its content is shown below.
Add tests as new files; existing tests and check settings may not be changed."""


class NotVerified(Exception):
    """The attempt cannot pass. `critique` tells the next attempt why."""


class RepoTask:
    def __init__(self, repos_root, task: Task, repo: RepoAssignment, payload: TaskPayload,
                 num_ctx: int | None = None):
        self.task, self.repo, self.payload = task, repo, payload
        self.num_ctx = num_ctx  # Ollama's window: file contents are cut to fit (context.py).
        self.tree = Worktree(repos_root, repo)
        self.base_files: list[str] = []
        self.shown: set[str] = set()
        self.allowed = repo.allowed_files or []  # Empty: no limit.
        self.changed: list[str] | None = None  # Reported with the check results.

    async def prepare(self) -> ProgressReport:
        base = await asyncio.to_thread(self.tree.create)
        return ProgressReport(
            run_id=self.task.run_id, sub_loop_id=self.payload.sub_loop_id or DEFAULT_SUB_LOOP,
            attempt=self.task.attempt, last_completed_stage=Stage.ISOLATE,
            next_action="write the change", branch=self.tree.branch, base_sha=base)

    def _scope(self) -> str:
        if not self.allowed:
            return ""
        return ("\n\nYou may change, add or delete only these files. If you touch any other "
                "file, tests included, the whole answer is refused:\n"
                + "\n".join(f"- {path}" for path in self.allowed))

    def _context(self) -> str:
        """The file list, plus the content of files the task names or this branch changed.

        File contents get only the room the task text, the critique and the list leave in
        Ollama's window, so the task itself is never what gets cut."""
        files, tree = self.tree.tracked(), self.tree
        self.base_files = tree.tracked(tree.base_sha)
        asked = f"{self.payload.prompt}\n{self.payload.critique or ''}".lower()
        changed = set(re.findall(r"^\+\+\+ b/(.+?)\t?$", tree.diff("HEAD"), re.M))

        def named(path: str) -> bool:
            return any(re.search(rf"(?<![\w./-]){re.escape(n)}(?![\w-])", asked)
                       for n in {path.lower(), path.lower().rsplit("/", 1)[-1]})

        listed = "\n".join(files[:MAX_LISTED])
        more = f"\n(and {len(files) - MAX_LISTED} more)" if len(files) > MAX_LISTED else ""
        head = f"\n\nFiles in the repository:\n{listed}{more}"
        # The critique is added after this by build_prompt, so it is counted here too.
        used = self.payload.prompt + FORMAT + self._scope() + head + (self.payload.critique or "")
        out, left = "", context.chars_left(self.num_ctx, used + " " * 200, MAX_CONTEXT)
        for path in sorted(files, key=lambda p: (p not in changed, p not in self.allowed)):
            if path not in changed and path not in self.allowed and not named(path):
                continue
            try:
                text = inside(tree.path, path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError, UnsafePath):
                continue  # Not shown, so it cannot be replaced either.
            cost = len(text) + len(path) + 40  # The text and the lines around it.
            if cost > left:
                continue
            left -= cost
            self.shown.add(path)
            out += f"\n\n=== FILE: {path} ===\n{text.rstrip()}\n=== END FILE ==="
        return head + out

    async def prompt(self) -> str:
        return self.payload.prompt + FORMAT + self._scope() + await asyncio.to_thread(self._context)

    def _check_scope(self, paths: list[str]) -> None:
        problem = file_scope.problem(paths, self.allowed)
        if problem:
            raise NotVerified(problem)

    def _write(self, answer: str) -> str:
        try:
            found = edits.parse(answer)
            self._check_scope([*found.write, *found.delete])  # Before anything is written.
            edits.apply(self.tree.path, found, self.base_files, self.shown,
                        self.repo.policy.allow_test_edits)
        except edits.EditRejected as exc:
            raise NotVerified(f"your change was not applied: {exc}") from None
        staged = self.tree.staged()
        self._check_scope(staged)  # What git would really commit, whatever the answer said.
        self.changed = staged if self.allowed else None
        head = self.tree.commit(f"{self.task.topic[:60]} (attempt {self.task.attempt})")
        if head is None:
            raise NotVerified("your answer did not change anything")
        if len(self.tree.diff(head)) > MAX_DIFF:
            raise NotVerified(f"the change is over {MAX_DIFF} characters, too large to review")
        return head

    async def write(self, answer: str) -> str:
        """Apply and commit the answer. Returns the commit the checks will look at."""
        return await asyncio.to_thread(self._write, answer)

    async def verify(self, head: str) -> list[CheckResult]:
        results = []
        for spec in self.repo.policy.checks:
            await asyncio.to_thread(self.tree.restore)
            results.append(await checks.run_check(spec, self.tree, head))
            log.info("task %s: check %s %s", self.task.task_id, spec.name, results[-1].status)
        return results

    async def finish(self, head: str, results: list[CheckResult]) -> str:
        """Snapshot the verified commit. Returns the text reviewers judge: checks and diff."""
        branch = await asyncio.to_thread(self.tree.snapshot, self.task.attempt, head)
        ran = "\n".join(f"- {r.name}: {r.status}, exit code {r.exit_code}, "
                        f"{r.duration_seconds:.1f} s" for r in results)
        diff = await asyncio.to_thread(self.tree.diff, head)
        return (f"Verified change on {branch} at {head[:12]}, based on {self.tree.base_sha[:12]}.\n\n"
                f"Automatic checks:\n{ran}\n\nDiff:\n{diff}")

    async def close(self) -> None:
        # Shielded: cancelling the job must not leave the folder behind.
        await asyncio.shield(asyncio.to_thread(self.tree.close))
