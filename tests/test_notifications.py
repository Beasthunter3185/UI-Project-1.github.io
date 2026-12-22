"""Persisted notifications for action items (schema v11). Temp DBs only."""
import pytest
from conftest import DASH

from coordinator import actions, migrate, notifications
from coordinator.db import Database
from coordinator.loop_schema import Trigger


def rows(app):
    with app.state.db.transaction() as conn:
        return notifications.list_items(conn)


def test_open_and_resolve_each_write_one_notification(app, client):
    with app.state.db.transaction() as conn:
        assert actions.open_item(conn, Trigger.REENTER_KEY, None, "prov1", "key lost")
        assert not actions.open_item(conn, Trigger.REENTER_KEY, None, "prov1", "again")
    assert [(n["kind"], n["trigger"]) for n in rows(app)] == [("action_opened", "reenter_key")]
    [item] = client.get("/action-items", headers=DASH).json()
    assert client.post(f"/action-items/{item['action_id']}/resolve", headers=DASH).status_code == 204
    assert client.post(f"/action-items/{item['action_id']}/resolve", headers=DASH).status_code == 204
    kinds = [n["kind"] for n in reversed(rows(app))]
    assert kinds == ["action_opened", "action_resolved"]  # The repeat dismissal wrote nothing.


def test_automatic_close_is_recorded_too(app):
    with app.state.db.transaction() as conn:
        actions.open_item(conn, Trigger.REENTER_KEY, None, "provX", "lost")
        assert actions.resolve_where(conn, Trigger.REENTER_KEY, None, "provX") == 1
        assert actions.resolve_where(conn, Trigger.REENTER_KEY, None, "provX") == 0
    assert [n["kind"] for n in reversed(rows(app))] == ["action_opened", "action_resolved"]


def test_read_state_is_persisted_and_read_all_needs_a_body(app, client):
    with app.state.db.transaction() as conn:
        for ref in ("a", "b", "c"):
            actions.open_item(conn, Trigger.REENTER_KEY, None, ref)
    body = client.get("/notifications?unread=true", headers=DASH).json()
    assert body["unread"] == 3 and len(body["items"]) == 3
    first = body["items"][0]["notification_id"]
    assert client.post(f"/notifications/{first}/read", headers=DASH).status_code == 204
    assert client.post(f"/notifications/{first}/read", headers=DASH).status_code == 204
    assert client.post("/notifications/999999/read", headers=DASH).status_code == 404
    assert client.get("/notifications", headers=DASH).json()["unread"] == 2
    assert client.post("/notifications/read-all", headers=DASH).status_code == 422  # Needs {}.
    assert client.post("/notifications/read-all", json={}, headers=DASH).json() == {"marked": 2}
    assert client.get("/notifications?unread=true", headers=DASH).json()["items"] == []
    assert len(client.get("/notifications", headers=DASH).json()["items"]) == 3
    assert client.get("/notifications", headers={"Authorization": "Bearer test-worker"}).status_code == 403


def test_the_table_is_pruned_to_the_newest_rows(app, monkeypatch):
    monkeypatch.setattr(notifications, "KEEP", 3)
    with app.state.db.transaction() as conn:
        for index in range(7):
            actions.open_item(conn, Trigger.REENTER_KEY, None, f"p{index}")
    kept = rows(app)
    assert len(kept) == 3 and [n["action_id"] for n in kept] == \
        [n["action_id"] for n in sorted(kept, key=lambda n: -n["notification_id"])]
    assert max(n["notification_id"] for n in kept) == 7


def test_approving_a_plan_notifies_and_the_schema_is_readable(app, client):
    client.post("/nodes/register", json={"node_id": "pc"}, headers={"Authorization": "Bearer test-worker"})
    run_id = client.post("/runs", json={"topic": "t", "auto_fan_out": False,
                         "preferred_backend": "ollama"}, headers=DASH).json()["run_id"]
    plan = {"run_id": run_id, "sub_loops": [{"sub_loop_id": "api", "goal": "<b>Add it</b>"}]}
    assert client.post(f"/runs/{run_id}/loop-schema", json=plan, headers=DASH).status_code == 201
    held = client.get(f"/runs/{run_id}/loop-schema", headers=DASH).json()
    assert held["status"] == "pending" and held["schema"]["sub_loops"][0]["goal"] == "<b>Add it</b>"
    none = client.get("/runs/nosuchrun000/loop-schema", headers=DASH)
    assert none.status_code == 404
    client.post(f"/runs/{run_id}/loop-schema/approve", headers=DASH)
    assert [n["kind"] for n in reversed(rows(app))] == ["action_opened", "action_resolved"]
    assert {n["trigger"] for n in rows(app)} == {"schema_needs_approval"}


def test_v10_database_upgrades_to_v11_and_keeps_its_rows(tmp_path):
    path = tmp_path / "v10.db"
    db = Database(path)
    with db.transaction() as conn:
        conn.execute("INSERT INTO providers (provider_id, label, kind, base_url, default_model, "
                     "api_key_enc, key_hint, allowed_roles, enabled, created_at, updated_at) "
                     "VALUES ('p1', 'Groq', 'groq', 'https://x/v1', 'm', '', '', '[]', 0, 1, 1)")
        conn.execute("INSERT INTO action_items (action_id, trigger, ref, created_at) "
                     "VALUES ('a1', 'reenter_key', 'p1', 5)")
        conn.execute("DROP TABLE notifications")
        conn.execute("PRAGMA user_version = 10")
    for _ in range(2):
        Database(path)
    with Database(path).transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 16
        assert conn.execute("SELECT provider_id FROM providers").fetchone()[0] == "p1"
        assert conn.execute("SELECT status FROM action_items").fetchone()[0] == "open"
        assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        notifications.add(conn, "action_opened", "a1", "reenter_key", None, "")
        with pytest.raises(Exception):
            notifications.add(conn, "bogus", "a1", "reenter_key", None, "")
