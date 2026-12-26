"""Persisted notifications for action items: what the operator was told, and what was read.

One row when an item opens and one when it closes, written in the caller's transaction by
`actions`, so an automatic close (a working key, an unblock) is recorded too. Short text only:
never keys, lease ids or provider response bodies. The table is pruned to the newest KEEP rows.
"""

import time

KEEP = 500
KINDS = ("action_opened", "action_resolved")


def add(conn, kind: str, action_id: str, trigger: str, run_id: str | None, detail: str) -> None:
    conn.execute("INSERT INTO notifications (kind, action_id, trigger, run_id, detail, "
                 "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (kind, action_id, str(trigger), run_id, detail, time.time()))
    conn.execute("DELETE FROM notifications WHERE notification_id NOT IN "
                 "(SELECT notification_id FROM notifications ORDER BY notification_id DESC "
                 "LIMIT ?)", (KEEP,))


def list_items(conn, unread_only: bool = False, limit: int = 100) -> list[dict]:
    where = "WHERE read_at IS NULL " if unread_only else ""
    rows = conn.execute(f"SELECT * FROM notifications {where}"
                        "ORDER BY notification_id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows.fetchall()]


def _line(rows: list) -> dict:
    """Opening and closing the same item is one line. rows: newest first."""
    new, unread = rows[0], [r["notification_id"] for r in rows if r["read_at"] is None]
    at = {r["kind"]: r["created_at"] for r in reversed(rows)}
    return {"trigger": new["trigger"], "run_id": new["run_id"], "detail": new["detail"],
            "opened_at": at.get("action_opened"), "closed_at": at.get("action_resolved"),
            "at": new["created_at"], "unread": unread}


def short(conn, days: int, count: int, more: int = 0) -> dict:
    """Every unread line first, then the newest read ones within the limits, and how many are left out.
    `more` adds that many read ones, whatever their age."""
    items: dict[str, list] = {}
    for row in conn.execute("SELECT * FROM notifications ORDER BY notification_id DESC"):
        items.setdefault(row["action_id"], []).append(row)
    lines = [_line(rows) for rows in items.values()]
    read = [line for line in lines if not line["unread"]]
    recent = sum(line["at"] > time.time() - days * 86400 for line in read)
    keep = min(recent, count) + more
    unread = [line for line in lines if line["unread"]]
    return {"unread": len(unread), "older": len(read[keep:]), "lines": unread + read[:keep]}


def unread_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]


def mark_read(conn, notification_id: int) -> bool:
    """False if there is no such notification. Marking a read one again is harmless."""
    found = conn.execute("SELECT 1 FROM notifications WHERE notification_id = ?",
                         (notification_id,)).fetchone()
    conn.execute("UPDATE notifications SET read_at = ? WHERE notification_id = ? "
                 "AND read_at IS NULL", (time.time(), notification_id))
    return found is not None


def mark_all_read(conn) -> int:
    return conn.execute("UPDATE notifications SET read_at = ? WHERE read_at IS NULL",
                        (time.time(),)).rowcount
