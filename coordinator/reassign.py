"""What happens to PC work when the PC is gone, switched off, or keeps crashing.

- A queued PC task moves down its own model list (hierarchy.py) once no PC could take it for
  AFTER_SECONDS. That costs no retry, and hierarchy.check applies every rule it always applies:
  repo development never leaves the PC, and a repo review only with cloud consent.
- A repo run tied to a lost PC may go to another one while it has no finished work, because
  its branches exist only on the PC that made them.
- A task that was held when its worker restarted, twice or more, waits longer each time.
Functions take a connection inside Database.transaction().
"""

import time

from pydantic import BaseModel

from . import db, hierarchy
from .models import NODE_ONLINE_TTL_SECONDS
from .routing import CLOUD_NODE

AFTER_SECONDS = 600
FIRST_WAIT, LONGEST_WAIT = 60, 900

_READY = ("SELECT 1 FROM nodes n WHERE n.compute_enabled = 1 AND n.last_seen > ? AND n.node_id != ? "
          "AND (? IS NULL OR EXISTS (SELECT 1 FROM node_roles a WHERE a.node_id = n.node_id "
          "AND a.role = ? AND a.approved = 1))")


class Waiting(BaseModel):
    """A queued task that no PC can take now."""

    task_id: str
    run_id: str
    topic: str
    role: str | None = None
    since: float
    moves_at: float | None = None  # When it goes to a cloud model. None: it waits for a PC.


def _ready(conn, role: str | None, node_id: str | None = None, other: bool = False) -> bool:
    """Is some PC (or this one, or one other than it) on and approved for the role?"""
    sql, values = _READY, [time.time() - NODE_ONLINE_TTL_SECONDS, CLOUD_NODE, role, role]
    if node_id:
        sql += f" AND n.node_id {'!=' if other else '='} ?"
        values.append(node_id)
    return conn.execute(sql + " LIMIT 1", values).fetchone() is not None


def _queued(conn) -> list:
    return conn.execute(
        "SELECT t.*, r.topic AS run_topic, r.repo_node_id FROM tasks t JOIN runs r USING (run_id) "
        "WHERE t.status = 'queued' AND t.provider_id IS NULL AND r.stage != 'BLOCKED' "
        f"AND r.removed_at IS NULL AND NOT ({db.REVIEW_WAITS}) ORDER BY t.created_at").fetchall()


def _free(conn, task) -> bool:
    """Untie a run from its lost PC if another PC is there and nothing was finished yet."""
    if not task["repo_node_id"] or not _ready(conn, task["role"], task["repo_node_id"], other=True):
        return False
    if conn.execute("SELECT 1 FROM runs WHERE run_id = ? AND fix_of IS NOT NULL", (task["run_id"],)).fetchone():
        return False  # It starts from a commit that only this PC has.
    if conn.execute("SELECT 1 FROM tasks WHERE run_id = ? AND repo_id IS NOT NULL "
                    "AND status IN ('done', 'leased')", (task["run_id"],)).fetchone():
        return False
    conn.execute("UPDATE runs SET repo_node_id = NULL WHERE run_id = ?", (task["run_id"],))
    db.add_event(conn, "run.pc_released", run_id=task["run_id"], node_id=task["repo_node_id"])
    return True


def sweep(conn, cooling=()) -> int:
    """Every few seconds. Returns how many tasks moved."""
    from . import leases  # Imported here: leases itself uses this module.
    now, moved = time.time(), 0
    for row in _queued(conn):
        own = row["repo_node_id"] if row["repo_id"] else None
        since = None if _ready(conn, row["role"], own) else row["no_worker_since"] or now
        if since != row["no_worker_since"]:
            conn.execute("UPDATE tasks SET no_worker_since = ? WHERE task_id = ?",
                         (since, row["task_id"]))
        if since is None or now - since < AFTER_SECONDS:
            continue
        if row["repo_id"]:
            _free(conn, row)  # The next sweep sees the other PC.
        elif hierarchy.step(conn, leases.to_task(row), "no PC could take it", cooling, wait=False):
            conn.execute("UPDATE tasks SET no_worker_since = NULL WHERE task_id = ?",
                         (row["task_id"],))
            moved += 1
    return moved


def waiting(conn, cooling=()) -> list[Waiting]:
    from . import leases
    return [Waiting(
        task_id=r["task_id"], run_id=r["run_id"], topic=r["run_topic"], role=r["role"],
        since=r["no_worker_since"], moves_at=r["no_worker_since"] + AFTER_SECONDS
        if hierarchy.below(conn, leases.to_task(r), cooling, wait=False) else None)
        for r in _queued(conn) if r["no_worker_since"]]


def restarted(conn, node_id: str) -> None:
    """The worker registered again. Work it held until then may be what brought it down.

    A lost connection alone does not count: the worker keeps running and never registers again.
    """
    for row in conn.execute("SELECT task_id, drops FROM tasks WHERE status = 'queued' "
                            "AND dropped_by = ?", (node_id,)).fetchall():
        drops = row["drops"] + 1
        wait = min(FIRST_WAIT * 2 ** min(drops - 2, 10), LONGEST_WAIT) if drops > 1 else None
        conn.execute("UPDATE tasks SET drops = ?, dropped_by = NULL, not_before = ? "
                     "WHERE task_id = ?", (drops, wait and time.time() + wait, row["task_id"]))
