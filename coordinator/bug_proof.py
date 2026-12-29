"""Bug fixes that prove the bug first (docs/bug-proof.md).

A part marked `fixes_bug` becomes two tasks on one PC. The first (tasks.bug_step = 'test') writes only a new test,
which must fail on the code as it is. The second ('fix') starts from that commit and may not change the test, which
must pass then. gates.py asks for both results. The coordinator never runs anything: the worker reports, and this
module says what a step must report, and which failures were there before.
Functions take a connection inside Database.transaction().
"""

import json

from . import combine, db, file_scope, project_checks
from .errors import LeaseError
from .gate_models import FIXED, PROJECT, SHOWN, BugStep, StopHookPolicy
from .loop_schema import is_test, proof_id

TEST, FIX = "test", "fix"
OUTPUT = 2500  # Characters of the failing test's output that the fixing model sees.
# SQL for a claim (tasks t, runs r, nodes n, repos rp): every task of a run that has such a part goes to a PC that can run
# one test file alone, because the run stays on the PC that takes its first task. For a project's own checks its owner wrote that command.
CAN_PROVE = ("(NOT EXISTS (SELECT 1 FROM tasks q WHERE q.run_id = t.run_id AND q.bug_step IS NOT NULL) "
             "OR (json_extract(n.hardware, '$.bug_proof') = 1 AND (NOT EXISTS (SELECT 1 FROM json_each(r.stop_hook_policy, '$.checks') need "
             "WHERE json_extract(need.value, '$.name') LIKE 'project:%') OR EXISTS (SELECT 1 FROM json_each(n.hardware, '$.projects') p "
             "WHERE p.key = rp.root_path AND json_extract(p.value, '$.one') = 1))))")
_REQUEST = ("A bug was reported. Before anyone fixes it, a test was written that should show it. The worker ran that test alone, three "
            "times, on the code as it is now, and it failed each time. Its output is with the work below. Answer one question: is this "
            "the bug that was reported? Compare what the test does, and why it failed, with the report. FAIL it if it failed for "
            "another reason: a mistake in the test, a wrong name, or an expectation the report does not contain. The bug is not fixed "
            "yet and that is right, so never fail the work for that.\n\nThe report: ")


def wanted(run, sub) -> bool:
    return run["repo_id"] is not None and sub.fixes_bug


def require(conn, run, schema) -> None:
    """Refuse a plan whose proof could not be made, before anyone approves it."""
    parts = [s for s in schema.sub_loops if s.fixes_bug]
    if not parts:
        return
    if run["repo_id"] is None:
        raise LeaseError(f"{parts[0].sub_loop_id} is marked as fixing a bug, and that needs a repo to run a test in")
    names = {s.sub_loop_id for s in schema.sub_loops}
    for sub in parts:
        if proof_id(sub.sub_loop_id) in names or len({proof_id(s.sub_loop_id) for s in parts}) < len(parts):
            raise LeaseError(f"give {sub.sub_loop_id} another name: the step that writes its test would have a name that is taken")
    checks = [c["name"] for c in json.loads(run["stop_hook_policy"])["checks"]]
    own = {c for c in checks if c.startswith(PROJECT)}
    folder = conn.execute("SELECT root_path FROM repos WHERE repo_id = ?", (run["repo_id"],)).fetchone()["root_path"]
    if own and not any(said.one and own <= set(said.checks) for said in project_checks.offers(conn, folder).values()):
        raise LeaseError(f"{parts[0].sub_loop_id} fixes a bug, so its new test must be run alone, and no PC has a command for that; "
                         "its owner writes it in Agent Worker, step 10, under One test file")
    if not own and "pytest" not in checks:
        raise LeaseError(f"{parts[0].sub_loop_id} fixes a bug, and that needs a check that runs tests: pytest or the project's own")


def test_payload(topic: str, sub) -> dict:
    """The first task's own words. The worker adds what its answer must look like."""
    return {"prompt": f"{topic}\n\nSub-loop {sub.sub_loop_id}: {sub.goal}{_notes(sub.brief)}", "goal": sub.goal,
            "sub_loop_id": proof_id(sub.sub_loop_id), "chain_roles": ["developer", "tester"]}


def _notes(brief) -> str:
    """The part's files are left out: they are where the fix goes."""
    lines = [*brief.invariants, *brief.risks] if brief else []
    return "\n\nAlso known:\n" + "\n".join(f"- {line}" for line in lines) if lines else ""


def review_request(topic: str, goal: str) -> str:
    return f"{_REQUEST}{topic}\n{goal}"


def expected(step: str | None, policy: StopHookPolicy) -> tuple[set[str], set[str]]:
    """(results a worker must report, results it may report). The first step's test must fail, so the checks that run all
    tests are left out there; only the PC knows whether a project's own check is one of those."""
    names = {c.name for c in policy.checks}
    if step == TEST:
        own = {n for n in names if n.startswith(PROJECT)}
        return (names - own - {"pytest"}) | {SHOWN}, own
    return names | ({FIXED} if step == FIX else set()), set()


def problem(task, changed: list[str] | None) -> str | None:
    """Why the first step's change is refused, or None."""
    if task.bug_step != TEST:
        return None
    if not changed:
        return "the worker did not say which files it changed; update the worker on the PC"
    other = sorted(f for f in changed if not is_test(f))
    return f"only new test files may be added in this step, not {', '.join(other[:file_scope.SHOWN])}" if other else None


def shown(conn, task, changed: list[str]) -> None:
    """The proof passed its gate. The combination may hold those tests too, although no part listed them."""
    for row in db.task_rows_for_run(conn, task.run_id):
        if row["allowed_files"] and json.loads(row["payload"]).get("sub_loop_id") == combine.PART:
            files = list(dict.fromkeys([*json.loads(row["allowed_files"]), *changed]))
            conn.execute("UPDATE tasks SET allowed_files = ? WHERE task_id = ?", (file_scope.dump(files), row["task_id"]))


def of(conn, task):
    """The finished first step that this fix builds on, or None."""
    needs = task.payload.get("depends_on") or []
    return next((r for r in db.task_rows_for_run(conn, task.run_id) if r["bug_step"] == TEST
                 and json.loads(r["payload"]).get("sub_loop_id") in needs), None) if task.bug_step == FIX else None


def forgives(conn, task) -> bool:
    """Whether tests that failed before the work are left out of the judgement, and failing ones run again."""
    return task.bug_step == FIX or combine.is_combined(task) and any(
        r["bug_step"] for r in db.task_rows_for_run(conn, task.run_id))


def known(conn, task) -> dict[str, list[str]]:
    """Check -> tests that failed on the commit the work started from. Empty if the PC never said."""
    if not forgives(conn, task):
        return {}
    first = of(conn, task)
    row = conn.execute("SELECT checks FROM baselines WHERE run_id = ? AND (? IS NULL OR base_sha = ?) ORDER BY reported_at LIMIT 1",
                       (task.run_id, first and first["base_sha"], first and first["base_sha"])).fetchone()
    return {c["name"]: c["failing"] for c in json.loads(row["checks"]) if c["failing"]} if row else {}


def step(conn, task) -> BugStep | None:
    """What the worker needs to know, in the claim reply."""
    if task.bug_step != FIX:
        return BugStep(kind=TEST) if task.bug_step == TEST else None
    first = of(conn, task)
    row = first and conn.execute("SELECT output FROM gate_results WHERE task_id = ? AND attempt = ? AND check_name = ?",
                                 (first["task_id"], first["attempt"], SHOWN)).fetchone()
    if not row:
        raise LeaseError("this fix has no finished test that shows the bug")
    return BugStep(kind=FIX, start=first["base_sha"], output=row["output"][-OUTPUT:])
