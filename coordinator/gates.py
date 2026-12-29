"""The stop_hook gate: records what a worker's checks found and refuses unverified work.

The worker runs the checks; this module decides. A repo task cannot pass, or leave GOVERN,
until every required check passed on the current attempt. Functions take a connection inside
Database.transaction().
"""

import json
import time

from . import bug_proof, db, runtime_keys
from .baseline_models import only_known
from .errors import LeaseError
from .gate_models import FIXED, OUTPUT_LIMIT, SHOWN, CheckResult, GateOutcome, StopHookPolicy

CRITIQUE_OUTPUT = 2500  # Characters of each failed check shown to the next attempt.


def _policy(conn, run_id: str) -> StopHookPolicy:
    return StopHookPolicy(**json.loads(db.run_row(conn, run_id)["stop_hook_policy"]))


def _rows(conn, task):
    return conn.execute("SELECT * FROM gate_results WHERE task_id = ? AND attempt = ?",
                        (task.task_id, task.attempt)).fetchall()


def _counts(row) -> bool:
    """Passed, or (only in the fix of a bug) failed in nothing but tests that failed before the work."""
    return row["status"] == "passed" or bool(row["known"])


def passed(conn, task) -> bool:
    rows, policy = _rows(conn, task), _policy(conn, task.run_id)
    must, _ = bug_proof.expected(task.bug_step, policy)
    needed = must - {c.name for c in policy.checks if not c.required}
    return needed <= {r["check_name"] for r in rows if _counts(r)} and all(_counts(r) for r in rows if r["required"])


def require_passed(conn, task) -> None:
    if task.repo_id is not None and not passed(conn, task):
        raise LeaseError("required stop_hook checks have not passed on this attempt")


def record(conn, task, node_id: str, head_sha: str, results: list[CheckResult],
           failing: dict[str, list[str]] | None = None) -> GateOutcome:
    """Store one attempt's results. The caller ends the attempt if they did not pass."""
    if task.repo_id is None:
        raise LeaseError("this task has no repo to verify")
    if task.stage != "GOVERN" or task.base_sha is None:
        raise LeaseError("results are accepted at GOVERN, after the base commit was reported")
    if head_sha == task.base_sha:
        raise LeaseError("nothing was changed, so there is nothing to verify")
    if _rows(conn, task):
        raise LeaseError("this attempt already has results")
    policy, names = _policy(conn, task.run_id), [r.name for r in results]
    must, may = bug_proof.expected(task.bug_step, policy)
    if len(set(names)) != len(names) or not must <= set(names) <= must | may:
        raise LeaseError("results must cover exactly the checks in the policy")
    required = {c.name: c.required for c in policy.checks} | {SHOWN: True, FIXED: True}
    before = bug_proof.known(conn, task)
    for r in results:
        db._insert(conn, "gate_results", {
            "run_id": task.run_id, "task_id": task.task_id, "attempt": task.attempt,
            "node_id": node_id, "check_name": r.name, "required": required[r.name],
            "status": r.status, "exit_code": r.exit_code,
            "duration_seconds": r.duration_seconds,
            "output": runtime_keys.redact(r.output)[-OUTPUT_LIMIT:], "head_sha": head_sha,
            "created_at": time.time(),
            "known": r.status == "failed" and only_known((failing or {}).get(r.name), before.get(r.name))})
    outcome = GateOutcome(passed=passed(conn, task), attempt=task.attempt)
    db.add_event(conn, "gate.recorded", task_id=task.task_id, run_id=task.run_id,
                 attempt=task.attempt, passed=outcome.passed,
                 checks={r["check_name"]: words(r) for r in _rows(conn, task)})
    return outcome


def words(row) -> str:
    """One result in plain words, for the story, the report and a pull request."""
    if row["known"]:
        return "failed only in tests that failed before this work"
    return row["status"] + (" (failed in some runs only)" if row["output"].startswith("Unsteady") else "")


def critique(conn, task) -> tuple[str, str]:
    """(one-line reason, text for the next attempt) for an attempt that did not pass."""
    bad = [r for r in _rows(conn, task) if r["required"] and not _counts(r)]
    reason = "stop_hook: " + ", ".join(f"{r['check_name']} {r['status']}" for r in bad)
    parts = [f"{r['check_name']}: {r['status']} (exit code {r['exit_code']})\n"
             f"{r['output'][-CRITIQUE_OUTPUT:]}" for r in bad]
    if task.bug_step == bug_proof.TEST:
        return reason, "Your new test does not show the bug yet. Write it again; do not fix the bug.\n\n" + "\n\n".join(parts)
    return reason, ("Automatic checks did not pass on your last change. If the code is wrong, fix it. If a test you added "
                    "is wrong, correct that test and return it whole; never delete a test to make the checks pass.\n\n") + "\n\n".join(parts)


def for_run(conn, run_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM gate_results WHERE run_id = ? ORDER BY gate_id", (run_id,))
    return [{**dict(r), "required": bool(r["required"]), "known": bool(r["known"])} for r in rows]
