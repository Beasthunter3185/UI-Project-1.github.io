"""SQLite (WAL) storage: schema, transactions and the event log."""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).with_name("state.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY,
    hardware TEXT NOT NULL,
    compute_enabled INTEGER NOT NULL DEFAULT 0,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    payload TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS leases (
    lease_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id),
    node_id TEXT NOT NULL REFERENCES nodes(node_id),
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH):
        self.path = Path(path)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")  # Persisted in the database file.
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        # One connection per operation keeps threadpool requests independent.
        conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def transaction(self):
        conn = self._connect()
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
        conn = self._connect()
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
