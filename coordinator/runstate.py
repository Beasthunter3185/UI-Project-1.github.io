"""Derives a run's stage and status from its tasks."""

import time

from . import db
from .models import RunStage, Stage, TaskStatus


def sync_run(conn, run_id: str | None, before: tuple | None = None) -> None:
    """Call inside the transaction that changed one of the run's tasks.

    BLOCKED/needs_review once any task has failed for good (and it stays that way),
    REACH/completed when every task is done, otherwise the least advanced stage.
    """
    run = db.run_row(conn, run_id) if run_id else None
    if run is None:
        return
    tasks = db.task_rows_for_run(conn, run_id)
    if run["stage"] == RunStage.BLOCKED or any(t["status"] == TaskStatus.FAILED for t in tasks):
        stage, status = RunStage.BLOCKED, "needs_review"
    elif tasks and all(t["status"] == TaskStatus.DONE for t in tasks):
        stage, status = RunStage.REACH, "completed"
    elif any(t["status"] != TaskStatus.QUEUED or t["attempt"] for t in tasks):
        pending = [t["stage"] for t in tasks if t["status"] != TaskStatus.DONE]
        stage, status = min(pending, key=list(Stage).index), "running"
    else:
        stage, status = Stage.FAN_OUT, "open"
    # updated_at moves even without a transition, so summary.md is rewritten.
    conn.execute("UPDATE runs SET stage = ?, status = ?, updated_at = ? WHERE run_id = ?",
                 (stage, status, time.time(), run_id))
    if (stage, status) != (before or (run["stage"], run["status"])):
        db.add_event(conn, "run.stage", run_id=run_id, stage=stage, status=status)
