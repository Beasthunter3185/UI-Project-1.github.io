import sqlite3

from conftest import DASH, WORKER

from coordinator.db import Database, init_db
from coordinator.migrate import SCHEMA_VERSION

V1 = """
CREATE TABLE nodes (node_id TEXT PRIMARY KEY, hardware TEXT NOT NULL,
    compute_enabled INTEGER NOT NULL DEFAULT 0, last_seen REAL NOT NULL);
CREATE TABLE tasks (task_id TEXT PRIMARY KEY, topic TEXT NOT NULL, payload TEXT NOT NULL,
    stage TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE leases (lease_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id),
    node_id TEXT NOT NULL REFERENCES nodes(node_id), expires_at REAL NOT NULL);
INSERT INTO tasks VALUES ('old', 't', '{}', 'FAN_OUT', 'queued', 1.0);
"""


def test_pragmas(tmp_path):
    with Database(tmp_path / "s.db").transaction() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_migrates_v1_and_is_idempotent(tmp_path):
    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.executescript(V1)
    old.close()
    init_db(path)
    init_db(path)
    with Database(path).transaction() as conn:
        row = conn.execute("SELECT * FROM tasks").fetchone()
        assert (row["task_id"], row["run_id"], row["role"]) == ("old", None, None)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_existing_task_pipeline_unchanged(client):
    client.post("/nodes/register", json={"node_id": "pc", "hardware": {}}, headers=WORKER)
    on = client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    assert on.status_code == 200 and on.json()["compute_enabled"] is True
    task = client.post("/tasks", json={"topic": "t", "payload": {"prompt": "p"}}, headers=DASH)
    assert task.status_code == 201
    claim = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    proof = {"node_id": "pc", "lease_id": claim["lease"]["lease_id"]}
    url = f"/tasks/{claim['task']['task_id']}"
    for stage in ("ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"):
        done = client.post(f"{url}/advance", json={**proof, "to_stage": stage}, headers=WORKER)
        assert done.status_code == 200
    assert client.get(url, headers=WORKER).json()["status"] == "done"
    missing = client.post("/tasks", json={"topic": "t", "run_id": "nope"}, headers=DASH)
    assert missing.status_code == 404
