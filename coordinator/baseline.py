"""How the checks stand on a run's starting commit, before any agent changed anything.

The worker runs the policy's checks once on the unchanged commit and reports names only. That is
what lets the dashboard say "test_total already fails" instead of leaving the operator to guess.
It is a heads-up, never a gate: a task may well be meant to fix those very tests.
"""

import json
import time

from . import db
from .baseline_models import BaselineReport
from .errors import LeaseError
from .models import Task
from .runtime_keys import snippet


def record(conn, task: Task, report: BaselineReport) -> None:
    """The first report for a run and commit is final; later ones are ignored."""
    if task.run_id is None or task.repo_id is None:
        raise LeaseError("only a task that changes files in a repo run has a baseline")
    if task.bug_step == "fix":  # It starts from a commit whose new test fails on purpose.
        raise LeaseError("the fix of a bug has no baseline of its own")
    if task.base_sha and task.base_sha != report.base_sha:
        raise LeaseError("report names a different base commit than this task's")
    checks = [{**c.model_dump(), "failing": [snippet(n) for n in c.failing],
               "summary": snippet(c.summary)} for c in report.checks]
    conn.execute("INSERT OR IGNORE INTO baselines VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (task.run_id, report.base_sha, report.node_id, snippet(report.subject),
                  report.committed_at, json.dumps(checks), time.time()))
    db.add_event(conn, "baseline.recorded", run_id=task.run_id, node_id=report.node_id,
                 base_sha=report.base_sha,
                 failing=sum(len(c["failing"]) for c in checks))


def read(conn, run_id: str) -> dict | None:
    """The newest report of a run, or None while the worker has not made one."""
    found = conn.execute("SELECT * FROM baselines WHERE run_id = ? ORDER BY reported_at DESC LIMIT 1",
                         (run_id,)).fetchone()
    if found is None:
        return None
    return {**dict(found), "checks": json.loads(found["checks"])}
