"""Accept anyway: the operator overrules a reviewer that blocked good work.

Only a reviewer's own BLOCK can be overruled, for one attempt, with a written reason. The work must
have finished with its checks passed: nothing here is a way around gates.require_passed. The review
keeps its BLOCK verdict; review_overrides (append-only) says who was overruled and why.
Functions take a connection inside Database.transaction().
"""

import json
import time

from pydantic import BaseModel

from . import actions, chain, checkpoints, db, gates, leases, runtime_keys
from .errors import LeaseError, NotFound
from .loop_schema import Trigger
from .models import RunStage, Stage, Task, TaskStatus, Verdict
from .runstate import sync_run


class BlockedReview(BaseModel):
    """A review the operator may overrule now."""

    task_id: str
    attempt: int
    role: str | None
    part: str
    problem: str  # The reviewer's words: untrusted, one line.


class AcceptedReview(BaseModel):
    task_id: str
    attempt: int
    role: str | None
    reason: str
    created_at: float


def _problem(conn, review: Task) -> str:
    """What the reviewer objected to. "" if no reviewer said BLOCK: a refused cloud call and a
    review without a readable verdict also end as BLOCK, but nobody judged anything there."""
    row = conn.execute("SELECT data FROM events WHERE type = 'task.verdict' AND "
                       "json_extract(data, '$.task_id') = ? ORDER BY id DESC LIMIT 1",
                       (review.task_id,)).fetchone()
    told = json.loads(row["data"]) if row else {}
    if told.get("attempt") != review.attempt or told.get("verdict") != Verdict.BLOCK:
        return ""
    if "problem" in told:
        return told["problem"]
    # Blocked before this version, which did not keep the reviewer's words.
    return "Open the review to read why." if told.get("reason") == "verdict given by the reviewing model" else ""


def _check(conn, review: Task) -> str:
    """The reviewer's problem, or a LeaseError saying why this cannot be accepted."""
    if review.payload.get("review") is not True or not review.parent_task_id:
        raise LeaseError("only a review can be accepted")
    problem = _problem(conn, review) if review.verdict == Verdict.BLOCK else ""
    if review.status != TaskStatus.FAILED or not problem:
        raise LeaseError("this review did not end in a reviewer's BLOCK")
    work = leases.get_task(conn, review.parent_task_id)
    if work.status != TaskStatus.DONE or work.verdict not in (Verdict.PASS, Verdict.WARN):
        raise LeaseError("the reviewed work is not finished")
    gates.require_passed(conn, work)
    return problem


def blocked(conn, run, tasks: list[Task]) -> list[BlockedReview]:
    if run["stage"] != RunStage.BLOCKED or run["removed_at"] is not None:
        return []
    found = []
    for task in tasks:
        try:
            problem = _check(conn, task)
        except LeaseError:
            continue
        found.append(BlockedReview(task_id=task.task_id, attempt=task.attempt, role=task.role,
                                   part=checkpoints.sub_loop_of(task), problem=problem))
    return found


def accepted(conn, run_id: str) -> list[AcceptedReview]:
    """Every override of the run, also those of earlier attempts."""
    return [AcceptedReview(**{k: r[k] for k in AcceptedReview.model_fields}) for r in conn.execute(
        "SELECT * FROM review_overrides WHERE run_id = ? ORDER BY override_id", (run_id,))]


def of_work(conn, task_id: str) -> list[AcceptedReview]:
    """The overrides that stand behind a finished task as it is now."""
    return [AcceptedReview(**{k: r[k] for k in AcceptedReview.model_fields}) for r in conn.execute(
        "SELECT o.* FROM review_overrides o JOIN tasks t USING (task_id) WHERE t.parent_task_id = ? "
        "AND t.status = 'done' AND t.verdict = 'BLOCK' AND o.attempt = t.attempt "
        "ORDER BY o.override_id", (task_id,))]


def accept(conn, run_id: str, task_id: str, attempt: int, reason: str) -> None:
    run = db.run_row(conn, run_id)
    if run is None:
        raise NotFound("unknown run")
    review = leases.get_task(conn, task_id)
    if review.run_id != run_id:
        raise NotFound("unknown task")
    if run["stage"] != RunStage.BLOCKED:
        raise LeaseError("run is not blocked")
    if review.attempt != attempt:
        raise LeaseError("the review ran again since; read the new one first")
    _check(conn, review)
    reason = runtime_keys.snippet(reason, 300)
    db._insert(conn, "review_overrides", {
        "run_id": run_id, "task_id": task_id, "work_task_id": review.parent_task_id,
        "role": review.role, "attempt": attempt, "reason": reason, "created_at": time.time()})
    db.add_event(conn, "review.accepted", run_id=run_id, task_id=task_id, role=review.role,
                 attempt=attempt, reason=reason)
    conn.execute("UPDATE tasks SET stage = ? WHERE task_id = ?", (Stage.REACH, task_id))
    leases.finish(conn, task_id, TaskStatus.DONE)
    review = leases.get_task(conn, task_id)
    checkpoints.record_stage(conn, review, None)
    chain.on_done(conn, review, accepted=True)
    actions.resolve_where(conn, Trigger.REVIEW_BLOCKED, run_id=run_id, ref=task_id)
    # sync_run never leaves BLOCKED by itself. Another failed task keeps the run blocked.
    conn.execute("UPDATE runs SET stage = ?, status = 'running' WHERE run_id = ?",
                 (Stage.FAN_OUT, run_id))
    sync_run(conn, run_id, before=(run["stage"], run["status"]))
