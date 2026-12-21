"""Node, task and lease state transitions.

Every function takes a connection that is inside Database.transaction().
"""

import json
import sqlite3
import time
import uuid

from . import actions, checkpoints, db, providers, routing, runtime_keys
from .db import add_event
from .loop_schema import Trigger
from .models import (LEASE_TTL_SECONDS, NODE_ONLINE_TTL_SECONDS, Lease, Node,
                     NodeStatus, Stage, StageTransition, Task, TaskStatus, Verdict)
from .runstate import sync_run


# A lease lapsing or a worker re-registering means it dropped work it was holding.
OFFLINE_REASONS = ("lease_expired", "node_registered")


class LeaseError(Exception):
    """A request that conflicts with current state (HTTP 409)."""


class NotFound(Exception):
    """An unknown node, task, run or artifact (HTTP 404)."""


def _node(conn: sqlite3.Connection, row: sqlite3.Row) -> Node:
    roles = db.role_rows(conn, row["node_id"])
    return Node(**{**dict(row), "hardware": json.loads(row["hardware"])},
                roles=[r["role"] for r in roles],
                declared_roles=[r["role"] for r in roles if r["declared"]],
                approved_roles=[r["role"] for r in roles if r["approved"]])


def get_node(conn: sqlite3.Connection, node_id: str) -> Node:
    row = db.node_row(conn, node_id)
    if row is None:
        raise NotFound("unknown node")
    return _node(conn, row)


def list_nodes(conn: sqlite3.Connection) -> list[NodeStatus]:
    cutoff = time.time() - NODE_ONLINE_TTL_SECONDS
    return [NodeStatus(**_node(conn, row).model_dump(), online=row["last_seen"] > cutoff)
            for row in db.node_rows(conn) if row["node_id"] != routing.CLOUD_NODE]


def to_task(row: sqlite3.Row) -> Task:
    return Task(**{**dict(row), "payload": json.loads(row["payload"])})


def get_task(conn: sqlite3.Connection, task_id: str) -> Task:
    row = db.task_row(conn, task_id)
    if row is None:
        raise NotFound("unknown task")
    return to_task(row)


def requeue(conn: sqlite3.Connection, lease: sqlite3.Row, reason: str) -> None:
    conn.execute("DELETE FROM leases WHERE lease_id = ?", (lease["lease_id"],))
    task = get_task(conn, lease["task_id"])
    if task.status != TaskStatus.LEASED:
        return  # A deferred-upload lease on a finished task just lapses.
    # Partial work is discarded, so the next holder restarts from the first stage.
    conn.execute(
        "UPDATE tasks SET status = ?, stage = ?, claimed_by = NULL, claimed_at = NULL, "
        "lease_id = NULL WHERE task_id = ?",
        (TaskStatus.QUEUED, Stage.FAN_OUT, lease["task_id"]),
    )
    add_event(conn, "task.requeued", task_id=lease["task_id"],
              node_id=lease["node_id"], reason=reason)
    if reason in OFFLINE_REASONS and task.run_id and lease["node_id"] != routing.CLOUD_NODE:
        # The worker vanished (or restarted) mid-task: the task is queued again, and the
        # operator can see which node dropped it. Cleared when someone leases it.
        actions.open_item(conn, Trigger.NODE_OFFLINE, task.run_id, task.task_id,
                          f"{reason} on node {lease['node_id']}")
    sync_run(conn, task.run_id)


def expire_stale(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT * FROM leases WHERE expires_at <= ?", (time.time(),))
    for lease in rows.fetchall():
        requeue(conn, lease, "lease_expired")


def release_node(conn: sqlite3.Connection, node_id: str, reason: str) -> None:
    rows = conn.execute("SELECT * FROM leases WHERE node_id = ?", (node_id,))
    for lease in rows.fetchall():
        requeue(conn, lease, reason)


def _gpu_vram(hardware: dict) -> int | None:
    """Largest GPU in the hardware profile; the dict is free-form, so be lenient."""
    gpus = hardware.get("gpus")
    sizes = [g.get("vram_mb") for g in gpus if isinstance(g, dict)] if isinstance(
        gpus, list) else []
    return max((size for size in sizes if isinstance(size, int)), default=None)


def register(conn: sqlite3.Connection, node_id: str, hardware: dict,
             roles: list[str] | None = None, active_model: str | None = None,
             backend: str | None = None, vram_mb: int | None = None) -> Node:
    # A (re)starting worker holds no jobs and must be switched ON again explicitly.
    release_node(conn, node_id, "node_registered")
    meta = {"active_model": active_model, "backend": backend,
            "vram_mb": _gpu_vram(hardware) if vram_mb is None else vram_mb}
    db.upsert_node(conn, node_id, hardware, time.time(), meta)
    if roles is not None:
        db.declare_roles(conn, node_id, roles)
    add_event(conn, "node.registered", node_id=node_id)
    return get_node(conn, node_id)


def set_compute(conn: sqlite3.Connection, node_id: str, enabled: bool) -> Node:
    get_node(conn, node_id)
    conn.execute("UPDATE nodes SET compute_enabled = ? WHERE node_id = ?", (enabled, node_id))
    if not enabled:
        release_node(conn, node_id, "compute_disabled")
    add_event(conn, "node.compute", node_id=node_id, enabled=enabled)
    return get_node(conn, node_id)


def update_roles(conn: sqlite3.Connection, node_id: str, roles: list[str]) -> Node:
    """Set the approved roles. Work under a revoked role is released at once."""
    get_node(conn, node_id)
    db.approve_roles(conn, node_id, roles, time.time())
    held = conn.execute(
        "SELECT l.*, t.role FROM leases l JOIN tasks t USING (task_id) WHERE l.node_id = ?",
        (node_id,)).fetchall()
    for lease in held:
        if lease["role"] and lease["role"] not in roles:
            requeue(conn, lease, "role_revoked")
    add_event(conn, "node.roles", node_id=node_id, roles=sorted(set(roles)))
    return get_node(conn, node_id)


def heartbeat(conn: sqlite3.Connection, node_id: str, lease_ids: list[str],
              active_model: str | None = None, backend: str | None = None,
              vram_mb: int | None = None):
    expire_stale(conn)  # First, so a late heartbeat cannot revive an expired lease.
    node = get_node(conn, node_id)
    now = time.time()
    sent = {"active_model": active_model, "backend": backend, "vram_mb": vram_mb}
    if any(v is not None and getattr(node, k) != v for k, v in sent.items()):
        add_event(conn, "node.capabilities", node_id=node_id)
    db.touch_heartbeat(conn, node_id, now, {
        "active_model": active_model, "backend": backend, "vram_mb": vram_mb})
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
    row = db.next_claimable_task(conn, node_id, TaskStatus.QUEUED)
    if row is None:
        return None, None
    return grant(conn, row["task_id"], node_id)


def grant(conn: sqlite3.Connection, task_id: str, node_id: str):
    """Lease a queued task the caller has already found to be eligible."""
    lease = Lease(lease_id=uuid.uuid4().hex, task_id=task_id, node_id=node_id,
                  expires_at=time.time() + LEASE_TTL_SECONDS)
    conn.execute("INSERT INTO leases VALUES (?, ?, ?, ?)",
                 (lease.lease_id, lease.task_id, lease.node_id, lease.expires_at))
    db.mark_claimed(conn, lease.task_id, node_id, lease.lease_id, time.time())
    conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?",
                 (TaskStatus.LEASED, lease.task_id))
    add_event(conn, "task.leased", task_id=lease.task_id, node_id=node_id)
    actions.resolve_where(conn, Trigger.NODE_OFFLINE, ref=lease.task_id)
    task = get_task(conn, lease.task_id)
    sync_run(conn, task.run_id)
    return task, lease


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


def require_running(conn, task_id: str, node_id: str, lease_id: str) -> None:
    """require_lease, plus: an upload-only lease cannot change a finished task."""
    require_lease(conn, task_id, node_id, lease_id)
    if get_task(conn, task_id).status != TaskStatus.LEASED:
        raise LeaseError("task is not running")


def create_task(conn: sqlite3.Connection, topic: str, payload: dict,
                run_id: str | None = None, role: str | None = None,
                parent_task_id: str | None = None, provider_id: str | None = None,
                preferred_backend: str | None = None,
                master_key: str | None = None, require_key: bool = True) -> Task:
    if run_id is not None and db.run_row(conn, run_id) is None:
        raise NotFound("unknown run")
    if parent_task_id is not None and get_task(conn, parent_task_id).run_id != run_id:
        raise LeaseError("parent task belongs to a different run")
    route = routing.resolve(conn, provider_id, preferred_backend, role,
                            payload.get("model"), run_id)
    if route["provider_id"]:
        if run_id is None:
            raise providers.ProviderConflict("cloud tasks need a run_id to store results")
        if not isinstance(payload.get("prompt"), str) or not payload["prompt"]:
            raise providers.ProviderConflict("cloud tasks need payload.prompt")
        if require_key:
            runtime_keys.require_usable(conn, route["provider_id"], master_key)
    task = Task(**route, task_id=uuid.uuid4().hex, topic=topic, payload=payload,
                created_at=time.time(), run_id=run_id, role=role,
                parent_task_id=parent_task_id)
    db.insert_task(conn, task.model_dump(mode="json"))
    sync_run(conn, run_id)
    add_event(conn, "task.created", task_id=task.task_id, stage=task.stage)
    return task


def finish(conn: sqlite3.Connection, task_id: str, status: TaskStatus) -> None:
    conn.execute("DELETE FROM leases WHERE task_id = ?", (task_id,))
    # claimed_by and claimed_at stay as the record of who finished it.
    conn.execute("UPDATE tasks SET status = ?, lease_id = NULL WHERE task_id = ?",
                 (status, task_id))


def advance(conn, task_id: str, node_id: str, lease_id: str, to_stage: Stage) -> Task:
    require_running(conn, task_id, node_id, lease_id)
    try:
        move = StageTransition(from_stage=get_task(conn, task_id).stage, to_stage=to_stage)
    except ValueError as exc:
        raise LeaseError(f"illegal transition to {to_stage}") from exc
    conn.execute("UPDATE tasks SET stage = ? WHERE task_id = ?", (move.to_stage, task_id))
    add_event(conn, "task.stage", task_id=task_id, node_id=node_id,
              from_stage=move.from_stage, to_stage=move.to_stage)
    if move.to_stage == Stage.REACH:
        # A worker that reports no verdict passed by reaching the end.
        conn.execute("UPDATE tasks SET verdict = COALESCE(verdict, ?) WHERE task_id = ?",
                     (Verdict.PASS, task_id))
        finish(conn, task_id, TaskStatus.DONE)
        add_event(conn, "task.done", task_id=task_id, node_id=node_id)
        from . import chain  # Imported here: chain itself uses this module.
        chain.on_done(conn, get_task(conn, task_id))
    # Immutable record of this stage change; the verdict is set by now at REACH.
    checkpoints.record_stage(conn, get_task(conn, task_id), node_id)
    sync_run(conn, get_task(conn, task_id).run_id)
    return get_task(conn, task_id)
