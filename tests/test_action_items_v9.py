"""Schema v9: action_items.trigger accepts repo_setup_suggested; v8 rows survive the rebuild."""
import sqlite3

import pytest
from conftest import DASH
from test_cloud_routing import env  # noqa: F401

from coordinator import actions, migrate
from coordinator.db import Database
from coordinator.loop_schema import Trigger

V8_ACTIONS = """
DROP TABLE action_items;
CREATE TABLE action_items (
    action_id TEXT PRIMARY KEY, run_id TEXT REFERENCES runs(run_id),
    trigger TEXT NOT NULL CHECK (trigger IN ('reenter_key', 'node_offline_mid_loop',
            'schema_needs_approval', 'retries_exhausted')),
    ref TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at REAL NOT NULL, resolved_at REAL);
CREATE UNIQUE INDEX idx_actions_open
    ON action_items(IFNULL(run_id, ''), trigger, ref) WHERE status = 'open';
CREATE INDEX idx_actions_status ON action_items(status, created_at);
"""
ROWS = [("a1", None, "reenter_key", "prov1", "held", "open", 10.0, None),
        ("a2", None, "retries_exhausted", "t1", "spent", "resolved", 11.0, 12.5),
        ("a3", None, "node_offline_mid_loop", "t2", "", "open", 13.0, None)]


def make_v8(path):
    Database(path)  # Creates the current shape, then it is put back to v8.
    raw = sqlite3.connect(path)
    raw.executescript(V8_ACTIONS)
    raw.executemany("INSERT INTO action_items VALUES (?,?,?,?,?,?,?,?)", ROWS)
    raw.execute("PRAGMA user_version = 8")
    raw.commit()
    raw.close()


def test_v8_upgrade_keeps_rows_and_indexes(tmp_path):
    path = tmp_path / "v8.db"
    make_v8(path)
    for _ in range(2):  # Repeating is harmless.
        Database(path)
    with Database(path).transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 14
        got = [tuple(r) for r in conn.execute(
            "SELECT action_id, run_id, trigger, ref, detail, status, created_at, resolved_at "
            "FROM action_items ORDER BY action_id")]
        assert got == ROWS
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {"idx_actions_open", "idx_actions_status"} <= names
        assert "action_items_v8" not in names
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        # The partial unique index still works: one open item per (run, trigger, ref).
        assert actions.open_item(conn, Trigger.REENTER_KEY, None, "prov1") is False
        assert actions.open_item(conn, Trigger.REENTER_KEY, None, "prov2") is True


def test_new_trigger_inserts_and_invalid_one_is_rejected(tmp_path):
    path = tmp_path / "v8.db"
    make_v8(path)
    with Database(path).transaction() as conn:
        assert actions.open_item(conn, Trigger.REPO_SETUP, None, "run-x", "no repo bound")
        assert actions.open_item(conn, Trigger.REPO_SETUP, None, "run-x") is False
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO action_items (action_id, trigger, created_at) "
                         "VALUES ('bad', 'made_up', 1)")


def test_failed_upgrade_leaves_v8_intact(tmp_path, monkeypatch):
    path = tmp_path / "v8.db"
    make_v8(path)

    monkeypatch.setattr(migrate, "_COPY_ACTIONS", "SELECT nope FROM missing")
    with pytest.raises(sqlite3.Error):
        Database(path)
    monkeypatch.undo()
    raw = sqlite3.connect(path)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == 8
    assert raw.execute("SELECT count(*) FROM action_items").fetchone()[0] == 3
    assert "repo_setup_suggested" not in raw.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'action_items'").fetchone()[0]
    raw.close()
    Database(path)  # A clean retry succeeds.


def test_repo_setup_item_is_listed_by_the_api(env):  # noqa: F811
    app, client, _ = env
    with app.state.db.transaction() as conn:
        actions.open_item(conn, Trigger.REPO_SETUP, None, "run-x", "suggest a repo")
    items = client.get("/action-items", headers=DASH).json()
    assert [(i["trigger"], i["ref"], i["status"]) for i in items] == [
        ("repo_setup_suggested", "run-x", "open")]
