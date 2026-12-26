"""The dashboard's run list: short, but never without a run that is not finished.

Display only. Nothing here changes or deletes a run; the limits are app_config.Display.
"""

import time

from pydantic import BaseModel

from .app_config import Display, load
from .entities import RunStage
from .loop_schema import Trigger


class RunLine(BaseModel):
    run_id: str
    topic: str
    stage: RunStage
    status: str
    created_at: float
    updated_at: float
    repo_node_id: str | None  # The PC that holds its branches.
    quiet: bool  # Unfinished without activity for display.stale_days: never put on show by itself.
    stale: bool  # Quiet, not started by anyone, and not waiting for the operator either.


class Overview(BaseModel):
    runs: list[RunLine]  # Newest first.
    older: int           # Finished runs left out.
    removed: int
    display: Display     # The limits, so the page needs no second request for its other lists.


def _line(row, quiet_before: float) -> RunLine:
    quiet = row["status"] != "completed" and row["updated_at"] < quiet_before
    return RunLine(**{k: row[k] for k in RunLine.model_fields if k not in ("quiet", "stale")}, quiet=quiet,
                   stale=quiet and row["status"] == "open" and not row["plan_waits"])


def overview(conn, more: int = 0) -> Overview:
    """`more` adds that many finished runs, whatever their age."""
    limits, now = load(conn).display, time.time()
    rows = conn.execute(
        "SELECT r.*, EXISTS (SELECT 1 FROM action_items a WHERE a.run_id = r.run_id AND a.trigger = ? "
        "AND a.status = 'open') AS plan_waits FROM runs r WHERE r.removed_at IS NULL AND r.status != 'completed'",
        (Trigger.SCHEMA_APPROVAL,)).fetchall()
    finished, recent = conn.execute(
        "SELECT COUNT(*), COUNT(CASE WHEN updated_at > ? THEN 1 END) FROM runs "
        "WHERE removed_at IS NULL AND status = 'completed'", (now - limits.run_days * 86400,)).fetchone()
    count = min(recent, limits.run_count) + more
    # By when they ended, so one that ran for weeks is not hidden the moment it finishes.
    rows += conn.execute("SELECT *, 0 AS plan_waits FROM runs WHERE removed_at IS NULL "
                         "AND status = 'completed' ORDER BY updated_at DESC LIMIT ?", (count,)).fetchall()
    lines = [_line(row, now - limits.stale_days * 86400) for row in rows]
    return Overview(runs=sorted(lines, key=lambda r: r.created_at, reverse=True),
                    older=max(0, finished - count), display=limits,
                    removed=conn.execute("SELECT COUNT(*) FROM runs WHERE removed_at IS NOT NULL").fetchone()[0])
