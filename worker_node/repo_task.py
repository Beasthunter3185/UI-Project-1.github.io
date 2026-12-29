"""A task that changes files: worktree, edits, commit, stop_hook checks, verified diff."""

import asyncio
import logging
import re

from coordinator import file_scope, project_rules
from coordinator.baseline_models import only_known
from coordinator.gate_models import FIXED, PROJECT, SHOWN, CheckResult, RepoAssignment
from coordinator.loop_schema import DEFAULT_SUB_LOOP, ProgressReport, is_test
from coordinator.models import Stage, Task

from . import bug_test, checks, context, edits, merging, notes, planning_looks, test_list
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
Return only files you change. You may replace a file only if its content was shown to you.
Add tests as new files; existing tests and check settings may not be changed.
If a test you added is wrong, correct it; never delete it to make the checks pass."""


class NotVerified(Exception):
    """The attempt cannot pass. `critique` tells the next attempt why."""


def keep_rejected(output_dir, task: Task, answer: str) -> None:
    """So the operator can see what the model wrote when it could not be used."""
    calls, thinking = getattr(answer, "calls", ()), getattr(answer, "thinking", "")
    if calls or (thinking and not answer.strip()):
        answer += f"\n\n--- no usable text; tool calls: {list(calls)}\n--- reasoning:\n{thinking}"
    if not answer:
        return
    folder = output_dir / "rejected"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in sorted(folder.glob("*.txt"), key=lambda p: p.stat().st_mtime)[:-19]:
            old.unlink(missing_ok=True)
        path = folder / f"{task.task_id}-attempt-{task.attempt}.txt"
        path.write_text(answer, encoding="utf-8")
        log.warning("task %s: the model's answer was not used; it is in %s", task.task_id, path)
    except OSError as exc:
        log.warning("task %s: could not keep the refused answer (%s)", task.task_id, exc)


class CannotStart(NotVerified):
    """No attempt could help: the operator has to change the plan."""


class RepoTask:
    def __init__(self, repos_root, task: Task, repo: RepoAssignment, payload: TaskPayload,
                 context_tokens: int | None = None, projects: str | None = None):
        self.task, self.repo, self.payload = task, repo, payload
        self.projects = projects  # The owner's setting for this PC (projects.py).
        self.context_tokens = context_tokens  # File contents get what room is left (context.py).
        self.tree = Worktree(repos_root, repo)
        self.base_files: list[str] = []
        self.shown: set[str] = set()
        self.allowed = repo.allowed_files or []  # Empty: no limit.
        self.conflict: merging.Conflict | None = None  # A merge git left open.
        self.changed: list[str] | None = None  # Reported with the check results.
        self.bug = repo.bug.kind if repo.bug else None  # "test" or "fix": half of a bug fix (bug_test.py).
        self.proof: list[str] = []  # The test files that show the bug.
        self.rules = ""  # AGENTS.md of the commit or branch the run starts from.

    def _prepare(self) -> str:
        # A part that builds on several others starts from their merge. Once reported, that is its base.
        first = bool(self.repo.merges) and not self.repo.combine and not self.repo.base_sha
        base = self.tree.create(self.repo.merges[0].sha if first else None)
        if first or self.repo.combine:
            try:
                merging.run(self.tree, self.repo.merges)
            except merging.Conflict as exc:
                if first:
                    raise CannotStart(f"cannot start from the parts it depends on: {exc}. Give one of them "
                                      "the file, or let one start after the other") from None
                self.conflict = exc
        if first:
            base = self.tree.base_sha = self.tree.head()
        self.rules = planning_looks.rules(self.tree.main, self.repo.base_ref)
        if self.bug == "fix":
            self.proof = [f for f in self.tree.changed(self.repo.bug.start, base) if is_test(f)]
        return base

    @property
    def ready_as_is(self) -> bool:
        """The parts merged cleanly and nobody has objected yet, so no model is needed."""
        return self.repo.combine and self.conflict is None and not self.payload.critique

    async def merged(self) -> str:
        head = await asyncio.to_thread(self.tree.head)
        self.changed = (await asyncio.to_thread(self._own_files)) if self.allowed else None
        return head

    def _own_files(self) -> list[str]:
        """What differs from the base, without the section notes this worker writes itself."""
        return [f for f in self.tree.staged() if not f.startswith(notes.FOLDER + "/")]

    async def prepare(self) -> ProgressReport:
        base = await asyncio.to_thread(self._prepare)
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

    async def at_base(self) -> bool:
        """True on a first try: the branch still sits on the commit it started from."""
        if self.bug == "fix":
            return False  # That commit holds a test that fails on purpose.
        if self.repo.merges:
            return False  # That commit is a merge of this run's own work, not where the run began.
        return await asyncio.to_thread(self.tree.head) == self.tree.base_sha

    async def describe_base(self) -> tuple[str, float | None]:
        return await asyncio.to_thread(self.tree.describe, self.tree.base_sha)

    def _context(self) -> str:
        """The file list, plus the content of files the task names or this branch changed.

        File contents get only the room the task text, the critique and the list leave in
        the model's context. A file left out can still be asked for (lookups.py)."""
        files, tree = self.tree.tracked(), self.tree
        # What the parts added counts as existing too, so a repair cannot weaken their new tests.
        self.base_files = [f for f in tree.tracked("HEAD" if self.repo.combine else tree.base_sha)
                           if not self.conflict or f not in self.conflict.files]
        sections = [*(self.payload.depends_on or []), self.payload.sub_loop_id]
        noted = [text for s in sections if s and (text := notes.read(tree.path, s))]
        known = {f for text in noted for f in notes.listed(text)}
        asked = f"{self.payload.prompt}\n{self.payload.critique or ''}".lower()
        changed = set(re.findall(r"^\+\+\+ b/(.+?)\t?$", tree.diff("HEAD"), re.M))
        broken = set(self.conflict.files) if self.conflict else set()
        changed |= broken

        def named(path: str) -> bool:
            return any(re.search(rf"(?<![\w./-]){re.escape(n)}(?![\w-])", asked)
                       for n in {path.lower(), path.lower().rsplit("/", 1)[-1]})

        listed = "\n".join(files[:MAX_LISTED])
        more = f"\n(and {len(files) - MAX_LISTED} more)" if len(files) > MAX_LISTED else ""
        about = "".join(f"\n\n{text.strip()}" for text in noted)
        if about:
            about = "\n\nNotes on the sections you build on:" + about
        ran = "" if self.bug == "test" else test_list.checks(self.repo.policy, self.repo.root_path, self.projects)
        head = f"{ran}{about}\n\nFiles in the repository:\n{listed}{more}"
        # The critique is added after this by build_prompt, so it is counted here too.
        used = self.payload.prompt + project_rules.section(self.rules) + self._open_merge() + self._format() + self._scope() + head + (self.payload.critique or "")
        out, left, about = "", context.chars_left(self.context_tokens, used + " " * 200, MAX_CONTEXT), []
        for path in sorted(files, key=lambda p: (p not in broken, p not in self.proof, p not in changed, p not in self.allowed)):
            if path not in self.proof and path not in changed and path not in self.allowed and path not in known and not named(path):
                continue
            try:
                text = inside(tree.path, path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError, UnsafePath):
                continue  # Not shown, so it cannot be replaced either.
            about.append(path)
            cost = len(text) + len(path) + 40  # The text and the lines around it.
            if cost > left:
                continue
            left -= cost
            self.shown.add(path)
            out += f"\n\n=== FILE: {path} ===\n{text.rstrip()}\n=== END FILE ==="
        # Last, so that it never takes room from a file.
        return head + out + test_list.related(tree.path, files, [*about, *self.allowed], asked, left)

    def _open_merge(self) -> str:
        if self.conflict is None:
            return ""
        return (f"\n\nGit could not merge the part {self.conflict.part}. These files hold both versions between "
                "conflict markers (<<<<<<<, =======, >>>>>>>). Write each of them complete, with the "
                "changes of both sides working together and no markers left:\n"
                + "\n".join(f"- {name}" for name in self.conflict.files))

    def _format(self) -> str:
        if self.bug == "test":
            return bug_test.WRITE.format(how=bug_test.how(self.repo.policy, self.projects, self.repo.root_path))
        if self.bug == "fix":
            return ("\n\nA test that shows this bug was added before your step: " + ", ".join(self.proof) + ". You may not change it. Fix the "
                    f"code so that it passes. This is what it says now:\n{self.repo.bug.output}{FORMAT}")
        return FORMAT

    async def prompt(self) -> str:
        return self.payload.prompt + project_rules.section(self.rules) + self._open_merge() + self._format() + self._scope() + await asyncio.to_thread(self._context)

    def _check_scope(self, paths: list[str]) -> None:
        problem = file_scope.problem(paths, self.allowed)
        if problem:
            raise NotVerified(problem)

    def _write(self, answer: str) -> str:
        try:
            found = edits.parse(answer)
            self._check_scope([*found.write, *found.delete])  # Before anything is written.
            if self.bug == "test":
                self._only_new_tests(found)
            edits.apply(self.tree.path, found, self.base_files, self.shown,
                        self.repo.policy.allow_test_edits and self.bug != "test", any(c.name.startswith(PROJECT) for c in self.repo.policy.checks))
        except edits.EditRejected as exc:
            raise NotVerified(f"your change was not applied: {exc}") from None
        if self.conflict:
            left = merging.still_marked(self.tree.path, self.conflict.files)
            if left:
                raise NotVerified(f"{self.conflict}. These still hold conflict markers: {', '.join(left)}")
            merging.finish(self.tree, self.conflict.part)
            try:
                merging.run(self.tree, self.repo.merges)
            except merging.Conflict as exc:  # The finished merge is kept; the next attempt does this one.
                raise NotVerified(str(exc)) from None
        staged = self._own_files()
        if self.bug == "test":
            for old in [f for f in staged if f not in found.write]:  # An earlier attempt's: this answer replaces it.
                inside(self.tree.path, old).unlink(missing_ok=True)
            staged = self._own_files()
            self.proof = self._runnable(staged)
        elif touched := sorted(set(staged) & set(self.proof)):  # Also where the policy lets existing tests be changed.
            raise NotVerified(f"{touched[0]} shows the bug and may not be changed; fix the code instead")
        self._check_scope(staged)  # What git would really commit, whatever the answer said.
        self.changed = staged if self.allowed or self.bug == "test" else None
        notes.write(self.tree.path, self.payload.sub_loop_id, self.payload.goal or self.task.topic, staged)
        tip = self.tree.head() if self.repo.combine and not self.conflict else None
        head = self.tree.commit(f"{self.task.topic[:60]} (attempt {self.task.attempt})")
        if head is None or head == tip:
            raise NotVerified("your answer did not change anything")
        if not self.repo.combine and len(self.tree.diff(head)) > MAX_DIFF:
            raise NotVerified(f"the change is over {MAX_DIFF} characters, too large to review")
        return head

    def _only_new_tests(self, found: edits.Edits) -> None:
        for path in found.write:
            if not is_test(path):
                raise NotVerified(f"{path} is not a test file. Only write the test now; the fix is the next step")
            if path in self.base_files:
                raise NotVerified(f"{path} exists already and may not be changed; put the test in a new file")
        if found.delete:
            raise NotVerified("nothing may be deleted in this step")

    def _runnable(self, files: list[str]) -> list[str]:
        """The new files with tests in them. Others are helpers of those."""
        with_tests = [f for f in files if test_list.names(f, inside(self.tree.path, f).read_text(encoding="utf-8", errors="replace"))]
        if not with_tests:
            raise NotVerified("no test was found in your answer; write it the way this repo's other tests are written")
        for f in with_tests:
            if bug_test.spec_for(self.repo.policy, self.projects, self.repo.root_path, f) is None:
                raise NotVerified(f"{f} cannot be run alone on this PC." + bug_test.how(self.repo.policy, self.projects, self.repo.root_path)[2:]
                                  + " Its path may hold only letters, digits and . _ - /")
        return with_tests

    async def write(self, answer: str) -> str:
        """Apply and commit the answer. Returns the commit the checks will look at."""
        return await asyncio.to_thread(self._write, answer)

    async def check(self, spec, head: str, only: str | None = None) -> CheckResult:
        """One check on this commit, or one test file alone."""
        await asyncio.to_thread(self.tree.restore)
        result = await checks.run_check(spec, self.tree, head, self.projects, only)
        log.info("task %s: check %s %s", self.task.task_id, only or spec.name, result.status)
        return result

    async def verify_base(self) -> list[CheckResult]:
        """The checks on the start commit, before any change."""
        run = bug_test.twice if self.repo.repeat else RepoTask.check
        return [await run(self, spec, self.tree.base_sha) for spec in self.repo.policy.checks]

    async def verify(self, head: str) -> list[CheckResult]:
        specs = self.repo.policy.checks
        if self.bug == "test":  # Its test must fail, so checks that run all tests would only say that again.
            specs = [s for s in specs if not bug_test.runs_tests(s.name, self.projects, self.repo.root_path)]
            return [*[await self.check(s, head) for s in specs], await bug_test.shown(self, self.proof, head)]
        run = bug_test.steady if self.repo.repeat else RepoTask.check
        results = [await run(self, spec, head) for spec in specs]
        return [*results, await bug_test.fixed(self, self.proof, head)] if self.bug == "fix" else results

    def failing(self, results: list[CheckResult]) -> dict[str, list[str]]:
        """Names of the tests that failed, for the coordinator to compare with those that failed before the work."""
        return {r.name: [n[:200] for n in r.failing] for r in results
                if self.repo.repeat and r.failing and len(r.failing) <= 200}

    def _evidence(self, results: list[CheckResult]) -> str:
        """What a reviewer must see besides the diff: the failure that shows the bug, or the test the fix had to pass."""
        said = next((r.output for r in results if r.name in (SHOWN, FIXED)), "")
        if self.bug == "test":
            return f"Nothing is fixed yet. {said}\n\n"
        if self.bug != "fix":
            return ""
        texts = "".join(f"\n--- {f} ---\n{inside(self.tree.path, f).read_text(encoding='utf-8', errors='replace')[:6000]}" for f in self.proof[:3])
        return f"{said.splitlines()[0] if said else ''}\nThat test, written before the fix:{texts}\n\n"

    async def finish(self, head: str, results: list[CheckResult], looked: str = "") -> str:
        """Snapshot the verified commit. Returns the text reviewers judge: checks and diff."""
        branch = await asyncio.to_thread(self.tree.snapshot, self.task.attempt, head)
        ran = "\n".join(f"- {r.name}: {r.status}, exit code {r.exit_code}, {r.duration_seconds:.1f} s"
                        + (" (only in tests that failed before this work: " + ", ".join(r.failing[:5]) + ")" if r.status == "failed" and only_known(r.failing, self.repo.known.get(r.name)) else "")
                        + (f". {r.output.splitlines()[0]}" if r.output.startswith("Unsteady") else "") for r in results)
        diff = await asyncio.to_thread(self.tree.diff, head)
        if len(diff) > MAX_DIFF:  # Only a combination: each part was read in full before.
            files = "\n".join(f"- {name}" for name in await asyncio.to_thread(self.tree.staged))
            diff = (f"[Too long to show whole: the first {MAX_DIFF} of {len(diff)} characters. "
                    f"All changed files:\n{files}]\n{diff[:MAX_DIFF]}")
        return (f"Verified change on {branch} at {head[:12]}, based on {self.tree.base_sha[:12]}.\n\n"
                f"Automatic checks:\n{ran}\n\n" + await asyncio.to_thread(self._evidence, results)
                + (f"The developer first looked at: {looked[:1000]}\n\n" if looked else "")
                + (project_rules.section(self.rules).lstrip() + "\n\n" if self.rules else "")
                + f"Diff:\n{diff}")

    async def close(self) -> None:
        # Shielded: cancelling the job must not leave the folder behind.
        await asyncio.shield(asyncio.to_thread(self.tree.close))
