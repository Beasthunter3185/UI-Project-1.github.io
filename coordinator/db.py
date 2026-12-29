"""SQLite (WAL) storage: connection setup and row-level helpers.

Helpers take a connection that is inside Database.transaction().
"""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import limits, migrate

DEFAULT_DB_PATH = Path(__file__).with_name("state.db")
BUSY_TIMEOUT_MS = 5000
# SQL, for a tasks row aliased t: a review whose parent has not finished.
REVIEW_WAITS = ("(IFNULL(json_type(t.payload, '$.review'), '') = 'true' AND EXISTS "
                "(SELECT 1 FROM tasks p WHERE p.task_id = t.parent_task_id "
                "AND p.status != 'done')) OR EXISTS (SELECT 1 FROM tasks a WHERE "
                "a.task_id = json_extract(t.payload, '$.after_task_id') AND a.status != 'done') "
                # Also waits for payload.after_task_id (the contrarian waits for the tester),
                # and for every task of the sub-loops in payload.depends_on (fan-out DAG).
                "OR EXISTS (SELECT 1 FROM json_each(json_extract(t.payload, '$.depends_on')) d "
                "JOIN tasks x ON x.run_id = t.run_id AND "
                "json_extract(x.payload, '$.sub_loop_id') = d.value AND x.status != 'done')")

def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


def init_db(path: Path) -> None:
    """Create or upgrade the database. Safe to run repeatedly."""
    conn = connect(path)
    try:
        migrate.init_db(conn)
    finally:
        conn.close()


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH):
        self.path = Path(path)
        init_db(self.path)

    @contextmanager
    def transaction(self):
        # One connection per operation keeps threadpool requests independent.
        conn = connect(self.path)
        try:
            # IMMEDIATE takes the write lock up front, so check-then-write (task
            # claims, lease validation) cannot interleave with another request.
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    def events_after(self, last_id: int, limit: int = 100) -> list[sqlite3.Row]:
        conn = connect(self.path)
        try:
            return conn.execute(
                "SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (last_id, limit)
            ).fetchall()
        finally:
            conn.close()


def add_event(conn: sqlite3.Connection, type_: str, **data) -> None:
    conn.execute(
        "INSERT INTO events (ts, type, data) VALUES (?, ?, ?)",
        (time.time(), type_, json.dumps(data)),
    )


def _insert(conn: sqlite3.Connection, table: str, values: dict) -> None:
    # Table and column names come only from this codebase, never from a request.
    conn.execute(
        f"INSERT INTO {table} ({', '.join(values)}) "
        f"VALUES ({', '.join('?' * len(values))})",
        tuple(values.values()),
    )


def _one(conn, sql: str, *args) -> sqlite3.Row | None:
    return conn.execute(sql, args).fetchone()


def _all(conn, sql: str, *args) -> list[sqlite3.Row]:
    return conn.execute(sql, args).fetchall()


# --- nodes and node_roles ---

def node_row(conn, node_id: str):
    return _one(conn, "SELECT * FROM nodes WHERE node_id = ?", node_id)


def node_rows(conn):
    return _all(conn, "SELECT * FROM nodes ORDER BY node_id")


def upsert_node(conn, node_id: str, hardware: dict, now: float, meta: dict) -> None:
    """Insert or refresh a node; compute is always left OFF."""
    conn.execute(
        "INSERT INTO nodes (node_id, hardware, compute_enabled, last_seen, registered_at, "
        "active_model, backend, vram_mb) VALUES (:node_id, :hardware, 0, :now, :now, "
        ":active_model, :backend, :vram_mb) ON CONFLICT(node_id) DO UPDATE SET "
        "hardware = excluded.hardware, compute_enabled = 0, last_seen = excluded.last_seen, "
        "active_model = excluded.active_model, backend = excluded.backend, "
        "vram_mb = excluded.vram_mb",
        {"node_id": node_id, "hardware": json.dumps(hardware), "now": now, **meta},
    )


def touch_heartbeat(conn, node_id: str, now: float, meta: dict) -> None:
    """Record a heartbeat. Metadata that was not sent keeps its stored value."""
    conn.execute(
        "UPDATE nodes SET last_seen = :now, last_heartbeat_at = :now, "
        "active_model = COALESCE(:active_model, active_model), "
        "backend = COALESCE(:backend, backend), vram_mb = COALESCE(:vram_mb, vram_mb) "
        "WHERE node_id = :node_id", {"node_id": node_id, "now": now, **meta})


def role_rows(conn, node_id: str):
    return _all(conn, "SELECT * FROM node_roles WHERE node_id = ? ORDER BY role", node_id)


def _keep_only_roles(conn, node_id: str, roles: list[str]) -> None:
    for row in role_rows(conn, node_id):
        if row["role"] not in roles:
            conn.execute("DELETE FROM node_roles WHERE node_id = ? AND role = ?",
                         (node_id, row["role"]))


def declare_roles(conn, node_id: str, roles: list[str]) -> None:
    """The worker's list is what it can do; a withdrawn role loses its approval."""
    _keep_only_roles(conn, node_id, roles)
    for role in set(roles):
        conn.execute(
            "INSERT INTO node_roles (node_id, role, declared) VALUES (?, ?, 1) "
            "ON CONFLICT(node_id, role) DO UPDATE SET declared = 1", (node_id, role))


def approve_roles(conn, node_id: str, roles: list[str], now: float) -> None:
    """The operator's list is exactly what is allowed."""
    _keep_only_roles(conn, node_id, roles)
    for role in set(roles):
        conn.execute(
            "INSERT INTO node_roles (node_id, role, declared, approved, approved_at) "
            "VALUES (?, ?, 0, 1, ?) ON CONFLICT(node_id, role) DO UPDATE SET "
            "approved = 1, approved_at = excluded.approved_at", (node_id, role, now))


# --- runs, tasks and artifacts ---

def insert_run(conn, values: dict) -> None:
    policy = values.get("stop_hook_policy")
    _insert(conn, "runs", {**values, "spec": json.dumps(values["spec"]), "tools": json.dumps(values["tools"]),
                           "stop_hook_policy": json.dumps(policy) if policy else None})


def run_row(conn, run_id: str):
    return _one(conn, "SELECT * FROM runs WHERE run_id = ?", run_id)


def run_rows(conn, limit: int, offset: int, stage: str | None = None, removed: bool = False):
    return _all(conn, "SELECT * FROM runs WHERE (removed_at IS NOT NULL) = ? AND stage = "
                "IFNULL(?, stage) ORDER BY created_at DESC LIMIT ? OFFSET ?",
                removed, stage, limit, offset)


def touch_run(conn, run_id: str, now: float) -> None:
    conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (now, run_id))


def insert_task(conn, values: dict) -> None:
    _insert(conn, "tasks", {**values, "payload": json.dumps(values["payload"])})


def task_row(conn, task_id: str):
    return _one(conn, "SELECT * FROM tasks WHERE task_id = ?", task_id)


def task_rows_for_run(conn, run_id: str):
    return _all(conn, "SELECT * FROM tasks WHERE run_id = ? ORDER BY created_at", run_id)


def next_claimable_task(conn, node_id: str, status: str, folders=(), without_model: bool = False):
    """The next task (claim_order.py) this node may take: role approved, run not BLOCKED, and for a
    review, its parent finished. folders: the repos this worker has. without_model: only work that needs none."""
    from .claim_order import DUE, NO_MODEL, ORDER
    from .desk import CLAIMABLE as MAY_LOOK
    from .repos import CLAIMABLE  # Imported here: these use this module themselves.
    return _one(
        conn,
        "SELECT t.task_id FROM tasks t LEFT JOIN runs r ON r.run_id = t.run_id "
        "WHERE t.status = ? AND t.provider_id IS NULL AND IFNULL(r.stage, '') != 'BLOCKED' "
        "AND r.removed_at IS NULL "
        "AND (t.role IS NULL "
        "OR t.role IN (SELECT role FROM node_roles WHERE node_id = ? AND approved = 1)) "
        f"AND NOT ({REVIEW_WAITS}) AND NOT {limits.pool_full_sql('t')} "
        f"AND {DUE} AND {CLAIMABLE} AND {MAY_LOOK} {f"AND {NO_MODEL}" if without_model else ""} ORDER BY {ORDER} LIMIT 1", status, node_id,
        json.dumps(list(folders)), node_id, node_id, node_id, node_id, node_id)


def mark_claimed(conn, task_id: str, node_id: str, lease_id: str, now: float) -> None:
    conn.execute(
        "UPDATE tasks SET claimed_by = ?, claimed_at = ?, lease_id = ?, "
        "attempt = attempt + 1, verdict = NULL WHERE task_id = ?", (node_id, now, lease_id, task_id))


def artifact_row(conn, run_id: str, artifact_id: str):
    return _one(conn, "SELECT * FROM artifacts WHERE run_id = ? AND artifact_id = ?",
                run_id, artifact_id)


def find_artifact(conn, run_id: str, task_id: str | None, kind: str, filename: str):
    """Look up by identity, matching idx_artifacts_identity."""
    return _one(conn, "SELECT * FROM artifacts WHERE run_id = ? AND IFNULL(task_id, '') = ? "
                "AND kind = ? AND filename = ?", run_id, task_id or "", kind, filename)


def artifact_at(conn, rel_path: str):
    return _one(conn, "SELECT * FROM artifacts WHERE rel_path = ?", rel_path)


def artifact_rows_for_run(conn, run_id: str):
    return _all(conn, "SELECT * FROM artifacts WHERE run_id = ? ORDER BY role, kind, filename",
                run_id)


def save_artifact(conn, values: dict) -> None:
    """Insert, or overwrite the metadata of an existing artifact with the same id."""
    updated = conn.execute(
        "UPDATE artifacts SET node_id = :node_id, content_type = :content_type, "
        "size_bytes = :size_bytes, sha256 = :sha256, created_at = :created_at "
        "WHERE artifact_id = :artifact_id", values)
    if not updated.rowcount:
        _insert(conn, "artifacts", values)
