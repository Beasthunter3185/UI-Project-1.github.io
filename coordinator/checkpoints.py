"""Append-only stage checkpoints and worker progress reports (metadata only).

Rows are only ever inserted: the table's triggers refuse UPDATE and DELETE. The
coordinator never runs git; branch and base_sha are what the worker reports.
"""

import json
import time

from .loop_schema import DEFAULT_SUB_LOOP, ProgressReport
from .models import Task


def sub_loop_of(task: Task) -> str:
    value = task.payload.get("sub_loop_id")
    return value if isinstance(value, str) and value else DEFAULT_SUB_LOOP


def record_stage(conn, task: Task, node_id: str | None) -> None:
    """One row per stage change, written in the same transaction as the change."""
    if task.run_id is None:
        return  # Checkpoints belong to a run.
    conn.execute(
        "INSERT INTO checkpoints (run_id, task_id, sub_loop_id, attempt, stage, verdict, "
        "role, node_id, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'stage', ?)",
        (task.run_id, task.task_id, sub_loop_of(task), task.attempt, task.stage,
         task.verdict, task.role, node_id, time.time()))


def record_report(conn, task: Task, node_id: str, report: ProgressReport) -> int:
    conn.execute(
        "INSERT INTO checkpoints (run_id, task_id, sub_loop_id, attempt, stage, verdict, "
        "role, node_id, source, branch, base_sha, artifact_refs, open_blockers, "
        "next_action, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'report', ?, ?, ?, ?, ?, ?)",
        (report.run_id, task.task_id, report.sub_loop_id, report.attempt,
         report.last_completed_stage, report.verdict, task.role, node_id, report.branch,
         report.base_sha, json.dumps(report.artifact_refs), json.dumps(report.open_blockers),
         report.next_action, time.time()))
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def for_run(conn, run_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM checkpoints WHERE run_id = ? ORDER BY checkpoint_id",
                        (run_id,)).fetchall()
    return [{**dict(r), "artifact_refs": json.loads(r["artifact_refs"]),
             "open_blockers": json.loads(r["open_blockers"])} for r in rows]
