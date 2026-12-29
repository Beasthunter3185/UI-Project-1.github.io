"""Runs the test of a bug: it must fail before the fix, every time, and pass after it (coordinator/bug_proof.py).

One test file is run alone: with plain pytest, or with the command the PC's owner wrote for one file of a project. Nothing here
takes a command from the coordinator or a model. A failing run of all tests is repeated before it counts, because some projects
have tests that fail now and then."""

import re

from coordinator.baseline_models import only_known
from coordinator.gate_models import FIXED, OUTPUT_LIMIT, PROJECT, SHOWN, CheckResult, CheckSpec

from . import projects, test_output

RUNS = 3
# The name goes into a command, so nothing in it may mean anything to a program or a shell.
_PLAIN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")

WRITE = """

This is the first of two steps to fix a bug. Do not fix anything now: write only a new test that shows the bug described above.
- It must fail on the code as it is now because of that bug, every time it runs, and pass once the bug is fixed.
- It must fail by its own check of the result, not by a mistake in the test, a missing import or a time limit.
- Test the behaviour the report describes, nothing it does not say.
- Put it in one new file where this repo keeps its tests, named the way its other tests are.{how}

Return the new file, or files, exactly like this:
=== FILE: path/from/the/repo/root ===
the whole content of the file
=== END FILE ===
Existing files may not be changed. If you did this step before, this answer replaces all of that one."""


def spec_for(policy, setting: str | None, repo: str, file: str) -> CheckSpec | None:
    """The check whose way of running tests is used for this one file, or None if it cannot be run alone here."""
    if not _PLAIN.fullmatch(file):
        return None
    own = [c for c in policy.checks if c.name.startswith(PROJECT)]
    if own:
        project = projects.parse(setting).get(repo)
        return own[0] if project and project.one else None
    return next((c for c in policy.checks if c.name == "pytest" and file.endswith(".py")), None)


def how(policy, setting: str | None, repo: str) -> str:
    project = projects.parse(setting).get(repo)
    if any(c.name.startswith(PROJECT) for c in policy.checks) and project and project.one:
        return f"\n- It is run alone, {RUNS} times, with `{project.one}`."
    return f"\n- It is run alone, {RUNS} times, with pytest, so it must be a .py file whose name starts with test_."


def runs_tests(name: str, setting: str | None, repo: str) -> bool:
    if name.startswith(PROJECT):
        project = projects.parse(setting).get(repo)
        own = project.checks.get(name.removeprefix(PROJECT)) if project else None
        return own is None or own.tests
    return name == "pytest"


def _say(result: CheckResult, line: str, **changes) -> CheckResult:
    """The line first, then as much of the output's end as fits."""
    return result.model_copy(update={"output": f"{line}\n\n{result.output[-(OUTPUT_LIMIT - len(line) - 2):]}".strip(), **changes})


async def _runs(work, files: list[str], head: str) -> list[list[CheckResult]]:
    seen = []
    for _ in range(RUNS):
        seen.append([await work.check(spec_for(work.repo.policy, work.projects, work.repo.root_path, f), head, f) for f in files])
        if any(r.status in ("timeout", "error") for r in seen[-1]):
            break  # Trying again would only take the same time.
    return seen


def _sum(name: str, seen: list[list[CheckResult]], status: str, pick: CheckResult, line: str) -> CheckResult:
    seconds = round(sum(r.duration_seconds for run in seen for r in run), 3)
    return _say(pick, line, name=name, status=status, duration_seconds=seconds, exit_code=0 if status == "passed" else pick.exit_code, failing=None)


async def shown(work, files: list[str], head: str) -> CheckResult:
    """The new test on the code as it is: this commit is the start commit and that test, nothing else."""
    seen = await _runs(work, files, head)
    flat = [r for run in seen for r in run]
    broken = next((r for r in flat if r.status in ("timeout", "error") or r.status == "failed" and (r.failing is None or test_output.not_loaded(r.failing))), None)
    if broken:
        why = "ran into the time limit" if broken.status == "timeout" else "could not be run as a test: no test in it reported a failure of its own"
        return _sum(SHOWN, seen, "timeout" if broken.status == "timeout" else "error", broken, f"The new test {why}.")
    failed = [{name for r in run for name in r.failing or []} for run in seen]
    pick = next((r for r in flat if r.status == "failed"), flat[0])
    if not any(failed):
        return _sum(SHOWN, seen, "failed", pick, "The new test passes on the code as it is, so it does not show the bug.")
    if any(names != failed[0] for names in failed):
        times = sum(bool(names) for names in failed)
        return _sum(SHOWN, seen, "failed", pick, f"Unsteady: the new test failed in {times} of {len(seen)} runs, or not always in the same place. It must fail the same way every time.")
    note = (" Take care: it ended in an error, not in a failed check of a result. That can be the bug, or only a mistake in how the test is set up."
            if test_output.crashed(pick.output) else "")
    return _sum(SHOWN, seen, "passed", pick, f"As it should, this failed in {len(seen)} of {len(seen)} runs on the code before any fix: {', '.join(sorted(failed[0]))[:600]}.{note}")


async def fixed(work, files: list[str], head: str) -> CheckResult:
    """The same test after the fix."""
    seen = await _runs(work, files, head)
    good = sum(all(r.status == "passed" for r in run) for run in seen)
    bad = next((r for run in seen for r in run if r.status != "passed"), None)
    names = ", ".join(files)[:600]
    if bad is None:
        return _sum(FIXED, seen, "passed", seen[0][0], f"The test that showed the bug passes in {good} of {len(seen)} runs, unchanged: {names}")
    line = f"Unsteady: the test that shows the bug passes in only {good} of {len(seen)} runs" if good else "The test that shows the bug still does not pass"
    return _sum(FIXED, seen, "failed" if good or bad.status == "failed" else bad.status, bad, f"{line}: {names}")


async def steady(work, spec: CheckSpec, head: str) -> CheckResult:
    """A check that fails is run again, and what two of three runs say counts. Failing only where it failed before the work is not failing."""
    known = work.repo.known.get(spec.name)

    def fine(r: CheckResult) -> bool:
        return r.status == "passed" or r.status == "failed" and only_known(r.failing, known)

    first = await work.check(spec, head)
    if fine(first) or first.status != "failed" or not runs_tests(spec.name, work.projects, work.repo.root_path):
        return first
    good, bad = [], [first]
    while len(good) < 2 and len(bad) < 2:
        again = await work.check(spec, head)
        (good if fine(again) else bad).append(again)
    names = ", ".join(n for n in dict.fromkeys(bad[0].failing or []) if n not in (known or []))[:300] or "it"
    if len(good) == 2:
        return _say(good[-1], f"Unsteady: {names} failed in 1 of 3 runs, so this does not count against the work.")
    return _say(bad[-1], f"Unsteady: failed in 2 of 3 runs ({names}).") if good else bad[-1]


async def twice(work, spec: CheckSpec, head: str) -> CheckResult:
    """For the start commit: only tests that fail in both runs count as failing before the work."""
    first = await work.check(spec, head)
    if first.status != "failed" or not first.failing or not runs_tests(spec.name, work.projects, work.repo.root_path):
        return first
    again = await work.check(spec, head)
    if again.status != "failed" or not again.failing:
        return again
    return again.model_copy(update={"failing": [n for n in again.failing if n in first.failing]})
