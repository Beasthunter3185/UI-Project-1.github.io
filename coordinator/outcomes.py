"""Verdicts, the retry cap, review rework, unblocking and deferred-upload leases."""

import json
import time
import uuid

from . import actions, db, gates, handoff_notes, hierarchy, leases, runtime_keys
from .loop_schema import Trigger
from .models import (LEASE_TTL_SECONDS, Lease, ReviewInput, RunStage, Stage, Task,
                     TaskStatus, UploadLease, Verdict)
from .runstate import sync_run

CRITIQUE_LIMIT = 8000


def _reopen(conn, task: Task, reason: str) -> None:
    """Queue a task again from the first stage, whatever state it is in."""
    lease = conn.execute("SELECT * FROM leases WHERE task_id = ?", (task.task_id,)).fetchone()
    if lease is not None and task.status == TaskStatus.LEASED:
        leases.requeue(conn, lease, reason)
        hierarchy.restart(conn, leases.get_task(conn, task.task_id))
        return
    # A finished task may still hold a deferred-upload lease.
    conn.execute("DELETE FROM leases WHERE task_id = ?", (task.task_id,))
    conn.execute(
        "UPDATE tasks SET status = ?, stage = ?, claimed_by = NULL, claimed_at = NULL, "
        "lease_id = NULL WHERE task_id = ?", (TaskStatus.QUEUED, Stage.FAN_OUT, task.task_id))
    db.add_event(conn, "task.requeued", task_id=task.task_id, reason=reason)
    hierarchy.restart(conn, leases.get_task(conn, task.task_id))


def _reviews_of(conn, task: Task) -> list[Task]:
    rows = conn.execute("SELECT * FROM tasks WHERE parent_task_id = ?", (task.task_id,))
    return [t for t in map(leases.to_task, rows.fetchall()) if t.payload.get("review") is True]


def _retry_cap(conn, run_id: str | None) -> int:
    run = db.run_row(conn, run_id) if run_id else None
    if run is None:
        return 0  # A task outside a run has no retries.
    rounds = run["max_rounds"]  # Attempts, so one more than retries. The lower limit wins.
    return run["max_retries"] if rounds is None else min(run["max_retries"], rounds - 1)


def _count_failure(conn, task_id: str) -> int:
    conn.execute("UPDATE tasks SET failures = failures + 1 WHERE task_id = ?", (task_id,))
    return db.task_row(conn, task_id)["failures"]


def _rework(conn, review: Task, critique: str) -> None:
    """Send the reviewed task back with the critique; the review then runs again.

    Rework and the parent's own failures share one budget, runs.max_retries.
    """
    parent = leases.get_task(conn, review.parent_task_id)
    exhausted = _count_failure(conn, parent.task_id) > _retry_cap(conn, parent.run_id)
    payload = {**parent.payload, "critique": critique[:CRITIQUE_LIMIT]}
    conn.execute("UPDATE tasks SET payload = ?, verdict = ? WHERE task_id = ?",
                 (json.dumps(payload), Verdict.FAIL, parent.task_id))
    db.add_event(conn, "task.rework", task_id=parent.task_id, run_id=parent.run_id,
                 review_task_id=review.task_id, exhausted=exhausted)
    if exhausted:
        # Both are marked failed so that unblocking redoes the work and its review.
        leases.finish(conn, review.task_id, TaskStatus.FAILED)
        leases.finish(conn, parent.task_id, TaskStatus.FAILED)
        for task_id in (review.task_id, parent.task_id):
            db.add_event(conn, "task.failed", task_id=task_id, reason="rework cap reached")
        actions.open_item(conn, Trigger.RETRIES_EXHAUSTED, parent.run_id, parent.task_id,
                          f"{review.role or 'review'} sent it back {parent.failures + 1} times. Last: "
                          + runtime_keys.snippet(handoff_notes.problems(critique), 220))
        return
    # Every review of the old output is stale; claiming waits for the parent.
    for other in _reviews_of(conn, parent):
        if other.status != TaskStatus.FAILED:
            _reopen(conn, other, "awaiting_rework")
    _reopen(conn, parent, "rework")


def record_verdict(conn, task_id: str, node_id: str, lease_id: str, verdict: Verdict,
                   reason: str = "", critique: str = "") -> Task:
    """PASS/WARN are stored and the worker carries on to REACH.

    A review with a critique that returns FAIL (or BLOCK with payload
    rework_on_block) sends its parent back. Otherwise FAIL retries this task
    until runs.max_retries is used up, and BLOCK ends it at once.
    """
    leases.require_running(conn, task_id, node_id, lease_id)
    task = leases.get_task(conn, task_id)
    if verdict in (Verdict.PASS, Verdict.WARN):
        gates.require_passed(conn, task)
    conn.execute("UPDATE tasks SET verdict = ?, outages = CASE WHEN ? = 'FAIL' THEN outages "
                 "ELSE 0 END WHERE task_id = ?", (verdict, verdict, task_id))
    problem = ""  # The reviewer's own words, kept only when a person has to read them.
    if verdict == Verdict.BLOCK and task.payload.get("review") is True and critique.strip():
        problem = runtime_keys.snippet(handoff_notes.problems(critique), 240)
    db.add_event(conn, "task.verdict", task_id=task_id, run_id=task.run_id, node_id=node_id,
                 role=task.role, verdict=verdict, attempt=task.attempt, reason=reason,
                 **({"problem": problem} if verdict == Verdict.BLOCK else {}))
    rejected = verdict in (Verdict.FAIL, Verdict.BLOCK)
    rework = (rejected and task.payload.get("review") is True and task.parent_task_id
              and critique.strip()
              and (verdict == Verdict.FAIL or task.payload.get("rework_on_block") is True))
    if rework:
        _rework(conn, task, critique)
    elif rejected:
        if task.repo_id and critique.strip():  # The next attempt is told what went wrong.
            payload = {**task.payload, "critique": critique[:CRITIQUE_LIMIT]}
            conn.execute("UPDATE tasks SET payload = ? WHERE task_id = ?",
                         (json.dumps(payload), task_id))
        # Only rejected attempts count; lease expiry and toggle-off do not.
        if verdict == Verdict.FAIL and _count_failure(conn, task_id) <= _retry_cap(
                conn, task.run_id):
            _reopen(conn, task, "attempt_failed")
        else:
            leases.finish(conn, task_id, TaskStatus.FAILED)
            db.add_event(conn, "task.failed", task_id=task_id, node_id=node_id, reason=problem or reason)
            if verdict == Verdict.FAIL:  # BLOCK is not a used-up retry budget.
                actions.open_item(conn, Trigger.RETRIES_EXHAUSTED, task.run_id, task_id,
                                  f"{task.role or 'task'} failed after its retries. Last: "
                                  + runtime_keys.snippet(reason, 220))
            elif task.repo_id:  # The PC could not start: only a different plan helps.
                actions.open_item(conn, Trigger.RETRIES_EXHAUSTED, task.run_id, task_id,
                                  f"{task.role or 'task'}: {runtime_keys.snippet(reason)}")
            elif task.payload.get("review") is True:
                actions.open_item(conn, Trigger.REVIEW_BLOCKED, task.run_id, task_id,
                                  f"{task.role or 'review'}: {problem or runtime_keys.snippet(reason)}")
    sync_run(conn, task.run_id)
    return leases.get_task(conn, task_id)


def unblock(conn, run_id: str, note: str = "", add_retries: int = 0) -> None:
    """Operator override: clear BLOCKED, requeue failed tasks with a fresh budget."""
    run = db.run_row(conn, run_id)
    if run is None:
        raise leases.NotFound("unknown run")
    if run["stage"] != RunStage.BLOCKED:
        raise leases.LeaseError("run is not blocked")
    # sync_run never leaves BLOCKED by itself, so clear it here first.
    conn.execute("UPDATE runs SET stage = ?, status = 'running', "
                 "max_retries = max_retries + ?, max_rounds = max_rounds + ? WHERE run_id = ?",
                 (Stage.FAN_OUT, add_retries, add_retries, run_id))
    tasks = [leases.to_task(row) for row in db.task_rows_for_run(conn, run_id)]
    requeued = [t for t in tasks if t.status == TaskStatus.FAILED]
    for task in requeued:
        conn.execute("UPDATE tasks SET failures = 0, verdict = NULL, outages = 0, "
                     "not_before = NULL WHERE task_id = ?",
                     (task.task_id,))
        _reopen(conn, task, "unblocked")
        for review in _reviews_of(conn, task):
            if review.status == TaskStatus.DONE:
                _reopen(conn, review, "unblocked")
    for trigger in (Trigger.RETRIES_EXHAUSTED, Trigger.REVIEW_BLOCKED):
        actions.resolve_where(conn, trigger, run_id=run_id)
    db.add_event(conn, "run.unblocked", run_id=run_id, note=note, add_retries=add_retries,
                 requeued=[t.task_id for t in requeued])
    # Compare with the state before the reset, so the change is announced.
    sync_run(conn, run_id, before=(run["stage"], run["status"]))


def review_input(conn, task: Task) -> ReviewInput | None:
    """The parent's newest result, skipping one left over from an earlier attempt."""
    if task.payload.get("review") is not True or not task.parent_task_id:
        return None
    parent = db.task_row(conn, task.parent_task_id)
    if parent is None:
        return None
    found = db.find_artifact(conn, task.run_id, parent["task_id"], "output",
                             f"{parent['task_id']}.json")
    if found and found["created_at"] < (parent["claimed_at"] or 0):
        found = None
    return ReviewInput(parent_node_id=parent["claimed_by"],
                       artifact_id=found and found["artifact_id"],
                       sha256=found and found["sha256"])


def require_review_of(conn, run_id: str, parent_task_id: str | None, task_id: str,
                      node_id: str, lease_id: str) -> None:
    """A worker may read an artifact only while reviewing the task that made it."""
    leases.require_running(conn, task_id, node_id, lease_id)
    task = leases.get_task(conn, task_id)
    if (task.payload.get("review") is not True or task.run_id != run_id
            or not parent_task_id or task.parent_task_id != parent_task_id):
        raise leases.LeaseError("this lease does not cover that artifact")


def upload_lease(conn, task_id: str, node_id: str, sha256: str) -> UploadLease:
    """A short lease so the node that finished a task can deliver its result late.

    "refused" is final; a disabled node gets HTTP 409 and should try again later.
    """
    leases.expire_stale(conn)
    if not leases.get_node(conn, node_id).compute_enabled:
        raise leases.LeaseError("compute is disabled for this node")
    row = db.task_row(conn, task_id)
    if (row is None or row["run_id"] is None or row["claimed_by"] != node_id
            or row["status"] not in (TaskStatus.DONE, TaskStatus.FAILED)):
        return UploadLease(status="refused")
    stored = db.find_artifact(conn, row["run_id"], task_id, "output", f"{task_id}.json")
    if stored and stored["sha256"] == sha256:
        return UploadLease(status="stored")
    lease = Lease(lease_id=uuid.uuid4().hex, task_id=task_id, node_id=node_id,
                  expires_at=time.time() + LEASE_TTL_SECONDS)
    conn.execute("DELETE FROM leases WHERE task_id = ?", (task_id,))
    conn.execute("INSERT INTO leases VALUES (?, ?, ?, ?)",
                 (lease.lease_id, lease.task_id, lease.node_id, lease.expires_at))
    return UploadLease(status="granted", lease=lease)
