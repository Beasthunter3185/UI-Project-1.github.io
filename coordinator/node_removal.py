"""Taking a PC out of service, and bringing it back (docs/worker-app.md).

A removed PC is shut out and hidden, never deleted: runs, leases and events keep its name. The mark
is the prefix of its token hash (enroll.access), which no token can ever produce.
Functions take a connection inside Database.transaction().
"""

import time
import uuid

from pydantic import BaseModel

from . import actions, db, enroll, leases, publish
from .errors import LeaseError, NotFound
from .loop_schema import Trigger
from .models import NODE_ONLINE_TTL_SECONDS

SHOWN = 3  # Runs named in a refusal; the rest are counted.


class Removal(BaseModel):
    """What the operator is told before removing a PC."""

    blocked: str  # Why it cannot be removed now, or "".
    unpublished: list[str]  # Finished repo work that is only on that PC as far as is known here.


class RemovedNode(BaseModel):
    node_id: str
    removed_at: float


def _node(conn, node_id: str):
    row = db.node_row(conn, node_id)
    if row is None:
        raise NotFound("unknown node")
    return row


def _named(topics: list[str]) -> str:
    more = len(topics) - SHOWN
    return ", ".join(f'"{t}"' for t in topics[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def _blocked(conn, node) -> str:
    node_id = node["node_id"]
    leases.expire_stale(conn)  # A lease that has run out holds nothing.
    # A PC that was shut out cannot reach us any more, whatever it was last seen doing.
    if (enroll.access(conn).get(node_id) not in ("withdrawn", "removed")
            and node["last_seen"] > time.time() - NODE_ONLINE_TTL_SECONDS):
        return "this PC is online; shut it out or close its worker first"
    if conn.execute("SELECT 1 FROM leases WHERE node_id = ?", (node_id,)).fetchone():
        return "this PC still holds a task; try again in a minute"
    # A repo run's branches are on the PC that started it, so no other PC can finish it.
    tied = [r["topic"] for r in conn.execute(
        "SELECT topic FROM runs WHERE repo_node_id = ? AND status != 'completed' "
        "AND removed_at IS NULL ORDER BY created_at DESC", (node_id,))]
    return (f"unfinished work can only go on there: {_named(tied)}. Finish or remove "
            f"{'that run' if len(tied) == 1 else 'those runs'} first") if tied else ""


def ask(conn, node_id: str) -> Removal:
    blocked = _blocked(conn, _node(conn, node_id))
    own = {r["run_id"] for r in conn.execute("SELECT run_id FROM runs WHERE repo_node_id = ?", (node_id,))}
    return Removal(blocked=blocked, unpublished=[
        f"{p.topic} ({p.part}, {p.repo_name})" for p in publish.ready(conn, 1000) if p.run_id in own])


def remove(conn, node_id: str) -> None:
    """Shut a PC out and hide it. Joining again, or restore, brings it back."""
    if why := _blocked(conn, _node(conn, node_id)):
        raise LeaseError(why)
    enroll.withdraw(conn, node_id)
    conn.execute("UPDATE node_tokens SET token_hash = ? WHERE node_id = ?",
                 (enroll.REMOVED + uuid.uuid4().hex, node_id))
    # Nobody is waiting for it any more.
    for task in conn.execute("SELECT task_id FROM tasks WHERE dropped_by = ?", (node_id,)).fetchall():
        actions.resolve_where(conn, Trigger.NODE_OFFLINE, ref=task["task_id"])
    db.add_event(conn, "node.removed", node_id=node_id)


def restore(conn, node_id: str) -> None:
    """Show it again, still shut out: only a new pairing lets it work."""
    _node(conn, node_id)
    if enroll.access(conn).get(node_id) != "removed":
        raise LeaseError("this PC was not removed")
    conn.execute("UPDATE node_tokens SET token_hash = ? WHERE node_id = ?",
                 ("none:" + uuid.uuid4().hex, node_id))
    db.add_event(conn, "node.restored", node_id=node_id)


def removed(conn) -> list[RemovedNode]:
    return [RemovedNode(node_id=r["node_id"], removed_at=r["revoked_at"]) for r in conn.execute(
        "SELECT node_id, revoked_at FROM node_tokens WHERE token_hash LIKE ? ORDER BY revoked_at DESC",
        (enroll.REMOVED + "%",))]
