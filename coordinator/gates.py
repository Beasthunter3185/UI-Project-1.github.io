"""The stop_hook gate: records what a worker's checks found and refuses unverified work.

The worker runs the checks; this module decides. A repo task cannot pass, or leave GOVERN,
until every required check passed on the current attempt. Functions take a connection inside
Database.transaction().
"""

import json
import time

from . import db, runtime_keys
from .errors import LeaseError
from .gate_models import OUTPUT_LIMIT, CheckResult, GateOutcome, StopHookPolicy

CRITIQUE_OUTPUT = 2500  # Characters of each failed check shown to the next attempt.


def _policy(conn, run_id: str) -> StopHookPolicy:
    return StopHookPolicy(**json.loads(db.run_row(conn, run_id)["stop_hook_policy"]))


def _rows(conn, task):
    return conn.execute("SELECT * FROM gate_results WHERE task_id = ? AND attempt = ?",
                        (task.task_id, task.attempt)).fetchall()


def passed(conn, task) -> bool:
    ok = {r["check_name"] for r in _rows(conn, task) if r["status"] == "passed"}
    return {c.name for c in _policy(conn, task.run_id).checks if c.required} <= ok


def require_passed(conn, task) -> None:
    if task.repo_id is not None and not passed(conn, task):
        raise LeaseError("required stop_hook checks have not passed on this attempt")


def record(conn, task, node_id: str, head_sha: str, results: list[CheckResult]) -> GateOutcome:
    """Store one attempt's results. The caller ends the attempt if they did not pass."""
    if task.repo_id is None:
        raise LeaseError("this task has no repo to verify")
    if task.stage != "GOVERN" or task.base_sha is None:
        raise LeaseError("results are accepted at GOVERN, after the base commit was reported")
    if head_sha == task.base_sha:
        raise LeaseError("nothing was changed, so there is nothing to verify")
    if _rows(conn, task):
        raise LeaseError("this attempt already has results")
    policy = {c.name: c for c in _policy(conn, task.run_id).checks}
    if sorted(r.name for r in results) != sorted(policy):
        raise LeaseError("results must cover exactly the checks in the policy")
    for r in results:
        db._insert(conn, "gate_results", {
            "run_id": task.run_id, "task_id": task.task_id, "attempt": task.attempt,
            "node_id": node_id, "check_name": r.name, "required": policy[r.name].required,
            "status": r.status, "exit_code": r.exit_code,
            "duration_seconds": r.duration_seconds,
            "output": runtime_keys.redact(r.output)[-OUTPUT_LIMIT:], "head_sha": head_sha,
            "created_at": time.time()})
    outcome = GateOutcome(passed=passed(conn, task), attempt=task.attempt)
    db.add_event(conn, "gate.recorded", task_id=task.task_id, run_id=task.run_id,
                 attempt=task.attempt, passed=outcome.passed,
                 checks={r.name: r.status for r in results})
    return outcome


def critique(conn, task) -> tuple[str, str]:
    """(one-line reason, text for the next attempt) for an attempt that did not pass."""
    bad = [r for r in _rows(conn, task) if r["required"] and r["status"] != "passed"]
    reason = "stop_hook: " + ", ".join(f"{r['check_name']} {r['status']}" for r in bad)
    parts = [f"{r['check_name']}: {r['status']} (exit code {r['exit_code']})\n"
             f"{r['output'][-CRITIQUE_OUTPUT:]}" for r in bad]
    return reason, ("Automatic checks did not pass on your last change. If the code is wrong, fix it. If a test you added "
                    "is wrong, correct that test and return it whole; never delete a test to make the checks pass.\n\n") + "\n\n".join(parts)


def for_run(conn, run_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM gate_results WHERE run_id = ? ORDER BY gate_id", (run_id,))
    return [{**dict(r), "required": bool(r["required"])} for r in rows]
