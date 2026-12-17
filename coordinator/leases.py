"""Node, task and lease state transitions.

Every function takes a connection that is inside Database.transaction().
"""

import json
import sqlite3
import time
import uuid

from .db import add_event
from .models import (LEASE_TTL_SECONDS, Lease, Node, Stage, StageTransition,
                     Task, TaskStatus)


class LeaseError(Exception):
    """A request that conflicts with current state (HTTP 409)."""


class NotFound(Exception):
    """An unknown node or task (HTTP 404)."""


def get_node(conn: sqlite3.Connection, node_id: str) -> Node:
    row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    if row is None:
        raise NotFound("unknown node")
    return Node(**{**dict(row), "hardware": json.loads(row["hardware"])})


def get_task(conn: sqlite3.Connection, task_id: str) -> Task:
    row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        raise NotFound("unknown task")
    return Task(**{**dict(row), "payload": json.loads(row["payload"])})


def _requeue(conn: sqlite3.Connection, lease: sqlite3.Row, reason: str) -> None:
    conn.execute("DELETE FROM leases WHERE lease_id = ?", (lease["lease_id"],))
    # Partial work is discarded, so the next holder restarts from the first stage.
    conn.execute(
        "UPDATE tasks SET status = ?, stage = ? WHERE task_id = ?",
        (TaskStatus.QUEUED, Stage.FAN_OUT, lease["task_id"]),
    )
    add_event(conn, "task.requeued", task_id=lease["task_id"],
              node_id=lease["node_id"], reason=reason)


def expire_stale(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT * FROM leases WHERE expires_at <= ?", (time.time(),))
    for lease in rows.fetchall():
        _requeue(conn, lease, "lease_expired")


def release_node(conn: sqlite3.Connection, node_id: str, reason: str) -> None:
    rows = conn.execute("SELECT * FROM leases WHERE node_id = ?", (node_id,))
    for lease in rows.fetchall():
        _requeue(conn, lease, reason)


def register(conn: sqlite3.Connection, node_id: str, hardware: dict) -> Node:
    # A (re)starting worker holds no jobs and must be switched ON again explicitly.
    release_node(conn, node_id, "node_registered")
    conn.execute(
        "INSERT INTO nodes VALUES (?, ?, 0, ?) ON CONFLICT(node_id) DO UPDATE SET "
        "hardware = excluded.hardware, compute_enabled = 0, last_seen = excluded.last_seen",
        (node_id, json.dumps(hardware), time.time()),
    )
    add_event(conn, "node.registered", node_id=node_id)
    return get_node(conn, node_id)


def set_compute(conn: sqlite3.Connection, node_id: str, enabled: bool) -> Node:
    get_node(conn, node_id)
    conn.execute("UPDATE nodes SET compute_enabled = ? WHERE node_id = ?", (enabled, node_id))
    if not enabled:
        release_node(conn, node_id, "compute_disabled")
    add_event(conn, "node.compute", node_id=node_id, enabled=enabled)
    return get_node(conn, node_id)


def heartbeat(conn: sqlite3.Connection, node_id: str, lease_ids: list[str]):
    expire_stale(conn)  # First, so a late heartbeat cannot revive an expired lease.
    node = get_node(conn, node_id)
    now = time.time()
    conn.execute("UPDATE nodes SET last_seen = ? WHERE node_id = ?", (now, node_id))
    active = []
    if node.compute_enabled:
        for lease_id in lease_ids:
            renewed = conn.execute(
                "UPDATE leases SET expires_at = ? WHERE lease_id = ? AND node_id = ?",
                (now + LEASE_TTL_SECONDS, lease_id, node_id),
            )
            if renewed.rowcount:
                active.append(lease_id)
    return node.compute_enabled, active


def claim(conn: sqlite3.Connection, node_id: str):
    """Lease the oldest queued task to the node, or return (None, None)."""
    expire_stale(conn)
    if not get_node(conn, node_id).compute_enabled:
        raise LeaseError("compute is disabled for this node")
    row = conn.execute(
        "SELECT task_id FROM tasks WHERE status = ? ORDER BY created_at LIMIT 1",
        (TaskStatus.QUEUED,),
    ).fetchone()
    if row is None:
        return None, None
    lease = Lease(lease_id=uuid.uuid4().hex, task_id=row["task_id"], node_id=node_id,
                  expires_at=time.time() + LEASE_TTL_SECONDS)
    conn.execute("INSERT INTO leases VALUES (?, ?, ?, ?)",
                 (lease.lease_id, lease.task_id, lease.node_id, lease.expires_at))
    conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?",
                 (TaskStatus.LEASED, lease.task_id))
    add_event(conn, "task.leased", task_id=lease.task_id, node_id=node_id)
    return get_task(conn, lease.task_id), lease


def require_lease(conn: sqlite3.Connection, task_id: str, node_id: str, lease_id: str) -> None:
    """The gate every job update passes: compute ON and a live lease on this task."""
    expire_stale(conn)
    if not get_node(conn, node_id).compute_enabled:
        raise LeaseError("compute is disabled for this node")
    held = conn.execute(
        "SELECT 1 FROM leases WHERE lease_id = ? AND task_id = ? AND node_id = ?",
        (lease_id, task_id, node_id),
    ).fetchone()
    if held is None:
        raise LeaseError("no active lease for this task")


def create_task(conn: sqlite3.Connection, topic: str, payload: dict) -> Task:
    task = Task(task_id=uuid.uuid4().hex, topic=topic, payload=payload, created_at=time.time())
    conn.execute(
        "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?)",
        (task.task_id, topic, json.dumps(payload), task.stage, task.status, task.created_at),
    )
    add_event(conn, "task.created", task_id=task.task_id, stage=task.stage)
    return task


def _finish(conn: sqlite3.Connection, task_id: str, status: TaskStatus) -> None:
    conn.execute("DELETE FROM leases WHERE task_id = ?", (task_id,))
    conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?", (status, task_id))


def advance(conn, task_id: str, node_id: str, lease_id: str, to_stage: Stage) -> Task:
    require_lease(conn, task_id, node_id, lease_id)
    try:
        move = StageTransition(from_stage=get_task(conn, task_id).stage, to_stage=to_stage)
    except ValueError as exc:
        raise LeaseError(f"illegal transition to {to_stage}") from exc
    conn.execute("UPDATE tasks SET stage = ? WHERE task_id = ?", (move.to_stage, task_id))
    add_event(conn, "task.stage", task_id=task_id, node_id=node_id,
              from_stage=move.from_stage, to_stage=move.to_stage)
    if move.to_stage == Stage.REACH:
        _finish(conn, task_id, TaskStatus.DONE)
        add_event(conn, "task.done", task_id=task_id, node_id=node_id)
    return get_task(conn, task_id)


def fail(conn, task_id: str, node_id: str, lease_id: str, reason: str) -> Task:
    require_lease(conn, task_id, node_id, lease_id)
    _finish(conn, task_id, TaskStatus.FAILED)
    add_event(conn, "task.failed", task_id=task_id, node_id=node_id, reason=reason)
    return get_task(conn, task_id)
