"""Removing runs from the dashboard, and bringing them back.

A removed run is hidden and stopped, not erased: its checkpoints and gate results are
append-only, and its files stay in the runs directory. Its stage does not change either, so a
BLOCKED run is still BLOCKED if it is restored. NOT_REMOVED keeps its tasks from being claimed.
Functions take a connection inside Database.transaction().
"""

import time

from . import actions, db, fanout, leases
from .errors import LeaseError, NotFound
from .loop_schema import Trigger


def require_present(conn, run_id: str | None) -> None:
    """Refuse a change to a removed run. An unknown run is for the caller to report."""
    run = db.run_row(conn, run_id) if run_id else None
    if run is not None and run["removed_at"] is not None:
        raise LeaseError("run was removed; restore it first")


def _run(conn, run_id: str):
    run = db.run_row(conn, run_id)
    if run is None:
        raise NotFound("unknown run")
    return run


def remove(conn, run_id: str) -> None:
    """Idempotent. A worker or cloud call still busy with it loses its lease and stops."""
    if _run(conn, run_id)["removed_at"] is not None:
        return
    for lease in conn.execute("SELECT l.* FROM leases l JOIN tasks t USING (task_id) "
                              "WHERE t.run_id = ?", (run_id,)).fetchall():
        leases.requeue(conn, lease, "run_removed")
    for trigger in Trigger:
        actions.resolve_where(conn, trigger, run_id=run_id)
    conn.execute("UPDATE runs SET removed_at = ? WHERE run_id = ?", (time.time(), run_id))
    db.add_event(conn, "run.removed", run_id=run_id)


def restore(conn, run_id: str) -> None:
    """Idempotent. Queued tasks may be claimed again, unless the run is BLOCKED."""
    if _run(conn, run_id)["removed_at"] is None:
        return
    conn.execute("UPDATE runs SET removed_at = NULL WHERE run_id = ?", (run_id,))
    if fanout.status(conn, run_id) == "pending":  # Its approval card was closed on removal.
        actions.open_item(conn, Trigger.SCHEMA_APPROVAL, run_id, run_id,
                          "restored plan awaits approval")
    db.add_event(conn, "run.restored", run_id=run_id)
