import sqlite3

import pytest
from conftest import DASH, WORKER
from test_runs import leased, new_run, upload

from coordinator import migrate
from coordinator.db import Database, init_db

# The previous schema (version 2), with rows that exercise every backfill.
V2 = """
CREATE TABLE nodes (node_id TEXT PRIMARY KEY, hardware TEXT NOT NULL,
    compute_enabled INTEGER NOT NULL DEFAULT 0, last_seen REAL NOT NULL);
CREATE TABLE node_roles (node_id TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    role TEXT NOT NULL, PRIMARY KEY (node_id, role));
CREATE TABLE runs (run_id TEXT PRIMARY KEY, topic TEXT NOT NULL, slug TEXT NOT NULL,
    status TEXT NOT NULL, spec TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL);
CREATE TABLE tasks (task_id TEXT PRIMARY KEY, topic TEXT NOT NULL, payload TEXT NOT NULL,
    stage TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
    run_id TEXT REFERENCES runs(run_id), role TEXT);
CREATE TABLE leases (lease_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id),
    node_id TEXT NOT NULL REFERENCES nodes(node_id), expires_at REAL NOT NULL);
CREATE TABLE artifacts (artifact_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id), task_id TEXT REFERENCES tasks(task_id),
    node_id TEXT REFERENCES nodes(node_id), role TEXT NOT NULL,
    filename TEXT NOT NULL COLLATE NOCASE, path TEXT NOT NULL, size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL, created_at REAL NOT NULL, UNIQUE (run_id, role, filename));
CREATE INDEX idx_tasks_queue ON tasks(status, created_at);
INSERT INTO nodes VALUES ('pc', '{"gpus": [{"vram_mb": 8000}, {"vram_mb": 12000}]}', 1, 5.0);
INSERT INTO node_roles VALUES ('pc', 'writer');
INSERT INTO runs VALUES ('r', 't', 't', 'open', '{}', '2026-01-01/t_r', 7.0);
INSERT INTO tasks VALUES ('k', 't', '{}', 'RUN', 'leased', 1.0, 'r', 'writer');
INSERT INTO leases VALUES ('l', 'k', 'pc', 9.0);
INSERT INTO artifacts VALUES ('a1','r',NULL,NULL,'writer','x.md','p/writer/x.md',1,'h',1.0);
INSERT INTO artifacts VALUES ('a2','r',NULL,NULL,'critic','X.md','p/critic/X.md',1,'h',2.0);
PRAGMA user_version = 2;
"""


def v2_db(tmp_path):
    path = tmp_path / "v2.db"
    conn = sqlite3.connect(path)
    conn.executescript(V2)
    conn.close()
    return path


def shape(path):
    """Columns and indexes, ignoring order (ALTER TABLE appends columns)."""
    with Database(path).transaction() as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        columns = {t: {tuple(r)[1:] for r in conn.execute(f"PRAGMA table_info({t})")}
                   for t in names}
        indexes = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    return columns, indexes


def test_upgrade_matches_fresh_and_backfills(tmp_path):
    path = v2_db(tmp_path)
    init_db(path)
    assert shape(path) == shape(tmp_path / "fresh.db")
    with Database(path).transaction() as conn:
        node = conn.execute("SELECT * FROM nodes").fetchone()
        assert (node["vram_mb"], node["registered_at"]) == (12000, 5.0)
        assert conn.execute("SELECT approved FROM node_roles").fetchone()[0] == 0
        run = conn.execute("SELECT * FROM runs").fetchone()
        assert (run["topic_slug"], run["run_dir"], run["updated_at"], run["stage"]) == (
            "t", "2026-01-01/t_r", 7.0, "FAN_OUT")
        task = conn.execute("SELECT * FROM tasks").fetchone()
        assert (task["lease_id"], task["claimed_by"], task["attempt"]) == ("l", "pc", 1)
        rows = conn.execute("SELECT kind, rel_path FROM artifacts ORDER BY created_at").fetchall()
        assert rows[0]["kind"] == "output" and rows[1]["kind"].startswith("dup-")
        assert [r["rel_path"] for r in rows] == ["p/writer/x.md", "p/critic/X.md"]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    init_db(path)


def test_failed_upgrade_changes_nothing(tmp_path, monkeypatch):
    path = v2_db(tmp_path)
    monkeypatch.setitem(migrate.BACKFILLS, ("tasks", "lease_id"), "SELECT * FROM nowhere")
    with pytest.raises(sqlite3.OperationalError):
        init_db(path)
    conn = sqlite3.connect(path)
    assert "slug" in [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    conn.close()


def claim(client):
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()


def test_role_gating_revocation_and_attempts(client):
    client.post("/nodes/register", json={"node_id": "pc", "roles": ["coder"]}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    task_id = client.post("/tasks", json={"topic": "t", "role": "coder"},
                          headers=DASH).json()["task_id"]
    assert claim(client)["task"] is None  # Declared is not approved.
    node = client.patch("/nodes/pc/roles", json={"roles": ["coder"]}, headers=DASH).json()
    assert node["declared_roles"] == node["approved_roles"] == ["coder"]
    first = claim(client)["task"]
    assert (first["attempt"], first["claimed_by"]) == (1, "pc") and "lease_id" not in first
    client.patch("/nodes/pc/roles", json={"roles": []}, headers=DASH)
    task = client.get(f"/tasks/{task_id}", headers=DASH).json()
    assert (task["status"], task["claimed_by"]) == ("queued", None)
    client.patch("/nodes/pc/roles", json={"roles": ["coder"]}, headers=DASH)
    assert claim(client)["task"]["attempt"] == 2


def test_blocked_run_not_claimable(client, app):
    run_id = new_run(client)["run_id"]
    leased(client, run_id)
    client.post("/tasks", json={"topic": "t", "run_id": run_id}, headers=DASH)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET stage = 'BLOCKED'")
    assert claim(client)["task"] is None


def test_run_task_and_node_metadata(client):
    body = {"topic": "t", "repo": "me/x", "branch": "main", "max_retries": 4}
    run = client.post("/runs", json=body, headers=DASH).json()
    assert (run["repo"], run["branch"], run["max_retries"], run["stage"]) == (
        "me/x", "main", 4, "FAN_OUT")
    assert run["run_dir"] == run["path"] and run["topic_slug"] == run["slug"]
    parent = client.post("/tasks", json={"topic": "p", "run_id": run["run_id"]},
                         headers=DASH).json()
    child = {"topic": "c", "run_id": run["run_id"], "parent_task_id": parent["task_id"]}
    assert client.post("/tasks", json=child, headers=DASH).status_code == 201
    stray = {"topic": "c", "parent_task_id": parent["task_id"]}
    assert client.post("/tasks", json=stray, headers=DASH).status_code == 409
    hardware = {"gpus": [{"vram_mb": 8000}]}
    client.post("/nodes/register", json={"node_id": "pc", "hardware": hardware}, headers=WORKER)
    client.post("/nodes/pc/heartbeat", json={"active_model": "m", "backend": "ollama"},
                headers=WORKER)
    client.post("/nodes/pc/heartbeat", json={}, headers=WORKER)
    node = client.get("/nodes", headers=DASH).json()[0]
    assert (node["active_model"], node["backend"], node["vram_mb"]) == ("m", "ollama", 8000)
    assert node["last_heartbeat_at"] >= node["registered_at"]


def test_artifact_identity(client, runs_root):
    run_id = new_run(client)["run_id"]
    plain = upload(client, run_id, b"plain").json()
    assert upload(client, run_id, b"plain").json()["artifact_id"] == plain["artifact_id"]
    proof = leased(client, run_id)
    typed = {**proof, "Content-Type": "text/markdown; charset=utf-8"}
    tasked = upload(client, run_id, b"task", headers=typed).json()
    logged = client.post(f"/runs/{run_id}/artifacts", content=b"log", headers=DASH,
                         params={"role": "writer", "filename": "a.txt", "kind": "log"}).json()
    stored = [plain, tasked, logged]
    assert len({a["artifact_id"] for a in stored}) == len({a["rel_path"] for a in stored}) == 3
    assert [(runs_root / a["rel_path"]).read_bytes() for a in stored] == [
        b"plain", b"task", b"log"]
    assert tasked["content_type"] == "text/markdown" and tasked["kind"] == "output"
    assert plain["content_type"] == "application/octet-stream"
    assert upload(client, run_id, role="critic").status_code == 409
    bad = client.post(f"/runs/{run_id}/artifacts", content=b"x", headers=DASH,
                      params={"role": "writer", "filename": "a", "kind": "../x"})
    assert bad.status_code == 422
