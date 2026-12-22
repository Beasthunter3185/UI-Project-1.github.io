"""Action items: what only the operator can settle (the "needs you" list).

At most one open item exists per (run, trigger, ref), so a repeating condition such as
a held cloud task does not pile up rows. Items hold short text only: never keys,
lease ids or provider response bodies.
"""

import time
import uuid

from . import db, notifications
from .loop_schema import ActionItem, Trigger

DETAIL_LIMIT = 300


def open_item(conn, trigger: Trigger, run_id: str | None, ref: str = "",
              detail: str = "") -> bool:
    """True if a new item was opened, False if one was already open."""
    action_id, detail = uuid.uuid4().hex, detail[:DETAIL_LIMIT]
    cursor = conn.execute(
        "INSERT OR IGNORE INTO action_items (action_id, run_id, trigger, ref, detail, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (action_id, run_id, trigger, ref, detail, time.time()))
    if cursor.rowcount:
        notifications.add(conn, "action_opened", action_id, trigger, run_id, detail)
        db.add_event(conn, "action.opened", run_id=run_id, trigger=str(trigger), ref=ref)
    return bool(cursor.rowcount)


def resolve_where(conn, trigger: Trigger, run_id: str | None = None,
                  ref: str | None = None) -> int:
    """Close open items of one trigger, optionally narrowed to a run and/or ref."""
    clauses, args = ["status = 'open'", "trigger = ?"], [trigger]
    for column, value in (("run_id", run_id), ("ref", ref)):
        if value is not None:
            clauses.append(f"{column} = ?")  # Column names are fixed above.
            args.append(value)
    where = " AND ".join(clauses)
    closing = conn.execute(f"SELECT action_id, trigger, run_id, detail FROM action_items "
                           f"WHERE {where}", args).fetchall()
    conn.execute(f"UPDATE action_items SET status = 'resolved', resolved_at = ? "
                 f"WHERE {where}", (time.time(), *args))
    for row in closing:
        notifications.add(conn, "action_resolved", *row)
    return len(closing)


def resolve_one(conn, action_id: str) -> bool:
    row = conn.execute("SELECT action_id, trigger, run_id, detail FROM action_items "
                       "WHERE action_id = ? AND status = 'open'", (action_id,)).fetchone()
    if row is None:
        return False  # Already closed, or unknown: nothing to record.
    conn.execute("UPDATE action_items SET status = 'resolved', resolved_at = ? "
                 "WHERE action_id = ?", (time.time(), action_id))
    notifications.add(conn, "action_resolved", *row)
    return True


def open_trigger(conn, action_id: str) -> tuple[str, str | None] | None:
    """(trigger, run_id) of an item that is still open, else None."""
    row = conn.execute("SELECT trigger, run_id FROM action_items WHERE action_id = ? "
                       "AND status = 'open'", (action_id,)).fetchone()
    return (row[0], row[1]) if row else None


def exists(conn, action_id: str) -> bool:
    return conn.execute("SELECT 1 FROM action_items WHERE action_id = ?",
                        (action_id,)).fetchone() is not None


def list_items(conn, status: str | None = "open", run_id: str | None = None) -> list[ActionItem]:
    clauses, args = [], []
    for column, value in (("status", status), ("run_id", run_id)):
        if value is not None:
            clauses.append(f"{column} = ?")
            args.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT * FROM action_items{where} ORDER BY created_at", args)
    return [ActionItem(**dict(r)) for r in rows.fetchall()]
