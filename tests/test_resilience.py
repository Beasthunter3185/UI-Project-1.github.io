"""Checkpoints, action items, requeue visibility, migration v8 and the free_only policy."""
import sqlite3

import httpx
import pytest
from conftest import DASH, WORKER
from fastapi.testclient import TestClient
from test_cloud_routing import KEY, add, env, get, provider, run, step  # noqa: F401
from test_provider_config import RUNTIME, config, keyless
from test_runs import leased, new_run

from coordinator import actions, migrate
from coordinator.config import Settings
from coordinator.db import Database
from coordinator.loop_schema import Trigger, ckpt_branch, wip_branch
from coordinator.main import create_app

SHA = "0123456789abcdef0123456789abcdef01234567"


def proof(headers):
    return {"node_id": headers["X-Node-Id"], "lease_id": headers["X-Lease-Id"]}


def items(client, **query):
    return client.get("/action-items", params=query, headers=DASH).json()


def advance_all(client, headers):
    url = f"/tasks/{headers['X-Task-Id']}"
    for stage in ("ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"):
        assert client.post(f"{url}/advance", json={**proof(headers), "to_stage": stage},
                           headers=WORKER).status_code == 200


# --- checkpoints -------------------------------------------------------------

def test_every_stage_change_writes_one_checkpoint(client):
    run_id = new_run(client)["run_id"]
    headers = leased(client, run_id)
    advance_all(client, headers)
    rows = client.get(f"/runs/{run_id}/checkpoints", headers=DASH).json()
    assert [r["stage"] for r in rows] == ["ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"]
    assert {(r["source"], r["sub_loop_id"], r["attempt"], r["node_id"]) for r in rows} == {
        ("stage", "main", 1, "pc")}
    assert rows[-1]["verdict"] == "PASS" and rows[0]["verdict"] is None
    assert client.get("/runs/nope/checkpoints", headers=DASH).status_code == 404
    assert client.get(f"/runs/{run_id}/checkpoints", headers=WORKER).status_code == 403


def test_checkpoints_are_append_only_and_rollback_still_works(app, client):
    run_id = new_run(client)["run_id"]
    advance_all(client, leased(client, run_id))
    db = app.state.db
    for statement in ("UPDATE checkpoints SET verdict = 'FAIL'", "DELETE FROM checkpoints"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with db.transaction() as conn:
                conn.execute(statement)
    with db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 5
    # An INSERT that is rolled back leaves nothing behind (the triggers only guard
    # UPDATE and DELETE), and the database is still writable afterwards.
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO checkpoints (run_id, task_id, sub_loop_id, attempt, "
                         "source, created_at) SELECT run_id, task_id, 'x', 1, 'stage', 0 "
                         "FROM checkpoints LIMIT 1")
            raise RuntimeError("abort")
    with db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 5
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_progress_report_stores_worker_git_metadata(client):
    run_id = new_run(client)["run_id"]
    headers = leased(client, run_id)
    url = f"/tasks/{headers['X-Task-Id']}/progress"
    report = {"run_id": run_id, "sub_loop_id": "main", "attempt": 1,
              "last_completed_stage": "RUN", "verdict": "PASS", "artifact_refs": ["a1"],
              "open_blockers": [], "next_action": "tester review",
              "branch": ckpt_branch(run_id, "main", 1), "base_sha": SHA}
    ok = client.post(url, json={**proof(headers), "report": report}, headers=WORKER)
    assert ok.status_code == 200 and ok.json()["checkpoint_id"] >= 1
    row = client.get(f"/runs/{run_id}/checkpoints", headers=DASH).json()[-1]
    assert (row["source"], row["branch"], row["base_sha"], row["artifact_refs"]) == (
        "report", ckpt_branch(run_id, "main", 1), SHA, ["a1"])
    wrong = ({**report, "branch": "main"}, {**report, "attempt": 2, "branch": wip_branch(
        run_id, "main")}, {**report, "sub_loop_id": "other",
                           "branch": wip_branch(run_id, "other")})
    assert [client.post(url, json={**proof(headers), "report": r}, headers=WORKER).status_code
            for r in wrong] == [422, 409, 409]
    assert client.post(url, json={**proof(headers), "report": report},
                       headers=DASH).status_code == 403
    assert len(client.get(f"/runs/{run_id}/checkpoints", headers=DASH).json()) == 1


# --- action items ------------------------------------------------------------

def test_node_offline_mid_loop_opens_then_clears_when_the_task_is_leased_again(app, client):
    run_id = new_run(client)["run_id"]
    headers = leased(client, run_id)
    task_id = headers["X-Task-Id"]
    with app.state.db.transaction() as conn:  # The worker went silent past the lease TTL.
        conn.execute("UPDATE leases SET expires_at = 0")
    assert client.get(f"/tasks/{task_id}", headers=DASH).json()["status"] == "queued"
    [item] = items(client)
    assert (item["trigger"], item["run_id"], item["ref"]) == (
        "node_offline_mid_loop", run_id, task_id)
    assert "lease_expired" in item["detail"] and "pc" in item["detail"]
    assert client.get(f"/runs/{run_id}", headers=DASH).json()["status"] == "running"  # not stuck
    client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER)
    assert items(client) == []
    assert [i["status"] for i in items(client, status="resolved")] == ["resolved"]


def test_switching_compute_off_on_purpose_is_not_an_offline_item(client):
    run_id = new_run(client)["run_id"]
    leased(client, run_id)
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert items(client) == []


def test_retries_exhausted_opens_and_unblock_resolves(client):
    run_id = client.post("/runs", json={"topic": "r", "auto_fan_out": False, "max_retries": 0},
                         headers=DASH).json()["run_id"]
    headers = leased(client, run_id)
    done = client.post(f"/tasks/{headers['X-Task-Id']}/verdict", headers=WORKER,
                       json={**proof(headers), "verdict": "FAIL", "reason": "bad"})
    assert done.status_code == 200
    assert client.get(f"/runs/{run_id}", headers=DASH).json()["stage"] == "BLOCKED"
    [item] = items(client)
    assert (item["trigger"], item["ref"]) == ("retries_exhausted", headers["X-Task-Id"])
    # Still sticky: only unblock leaves BLOCKED, and it closes the item.
    assert client.post(f"/action-items/{item['action_id']}/resolve",
                       headers=DASH).status_code == 204
    assert client.get(f"/runs/{run_id}", headers=DASH).json()["stage"] == "BLOCKED"
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).status_code == 200
    assert items(client) == []


def test_a_block_verdict_is_not_a_used_up_retry_budget(client):
    run_id = new_run(client)["run_id"]
    headers = leased(client, run_id)
    client.post(f"/tasks/{headers['X-Task-Id']}/verdict", headers=WORKER,
                json={**proof(headers), "verdict": "BLOCK"})
    assert items(client) == []


def test_action_items_dedupe_resolve_and_reopen(app, client):
    run_id = new_run(client)["run_id"]
    with app.state.db.transaction() as conn:
        assert actions.open_item(conn, Trigger.SCHEMA_APPROVAL, run_id, "", "plan v1")
        assert not actions.open_item(conn, Trigger.SCHEMA_APPROVAL, run_id, "", "again")
    [item] = items(client, run_id=run_id)
    assert item["trigger"] == "schema_needs_approval" and item["detail"] == "plan v1"
    assert client.post(f"/action-items/{item['action_id']}/resolve", headers=DASH).status_code == 204
    assert client.post(f"/action-items/{item['action_id']}/resolve", headers=DASH).status_code == 204
    assert client.post("/action-items/nope/resolve", headers=DASH).status_code == 404
    with app.state.db.transaction() as conn:  # Resolved items do not block a new one.
        assert actions.open_item(conn, Trigger.SCHEMA_APPROVAL, run_id, "", "plan v2")
    assert [i["detail"] for i in items(client)] == ["plan v2"]
    assert client.get("/action-items", headers=WORKER).status_code == 403
    assert client.get("/action-items?status=bogus", headers=DASH).status_code == 422


def test_reenter_key_when_a_wiped_runtime_key_holds_a_cloud_task(env):
    app, client, cloud = env  # A master key is set, but the provider is keyless.
    pid = keyless(client)
    config(client, pid, api_key=RUNTIME)
    run_id = client.post("/runs", json={"topic": "t", "provider_id": pid, "auto_fan_out": False},
                         headers=DASH).json()["run_id"]
    task = add(client, run_id).json()
    client.delete(f"/providers/{pid}/credentials", headers=DASH)  # What a restart does.
    step(app)
    [item] = items(client)
    assert (item["trigger"], item["run_id"], item["ref"]) == ("reenter_key", run_id, pid)
    assert RUNTIME not in str(item) and cloud.requests == []
    step(app)  # Still held: no duplicate.
    assert len(items(client)) == 1
    config(client, pid, api_key=RUNTIME)  # The operator re-enters it.
    step(app)
    assert get(client, f"/tasks/{task['task_id']}")["status"] == "done"
    assert items(client) == []


def test_reenter_key_is_flagged_even_with_no_master_key_at_all(tmp_path):
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard")
    app = create_app(settings, db_path=tmp_path / "s.db", runs_root=tmp_path / "r")
    client = TestClient(app)
    pid = keyless(client)
    config(client, pid, api_key=RUNTIME)
    run_id = client.post("/runs", json={"topic": "t", "provider_id": pid, "auto_fan_out": False},
                         headers=DASH).json()["run_id"]
    add(client, run_id)
    client.delete(f"/providers/{pid}/credentials", headers=DASH)
    step(app)
    assert [i["trigger"] for i in items(client)] == ["reenter_key"]


# --- migration ---------------------------------------------------------------

def test_v7_database_upgrades_in_place_and_keeps_its_rows(tmp_path):
    path = tmp_path / "live.db"
    db = Database(path)
    with db.transaction() as conn:
        conn.execute("INSERT INTO providers (provider_id, label, kind, base_url, default_model, "
                     "api_key_enc, key_hint, allowed_roles, enabled, created_at, updated_at) "
                     "VALUES ('p1', 'Groq', 'groq', 'https://x/v1', 'm', '', '', '[]', 0, 1, 1)")
        conn.execute("DROP TABLE checkpoints")
        conn.execute("DROP TABLE action_items")
        conn.execute("ALTER TABLE providers DROP COLUMN free_only")
        conn.execute("PRAGMA user_version = 7")
    for _ in range(2):  # Opening the database upgrades it; repeating is harmless.
        Database(path)
    with Database(path).transaction() as conn:
        row = conn.execute("SELECT * FROM providers").fetchone()
        assert (row["provider_id"], row["enabled"], row["free_only"]) == ("p1", 0, 0)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 12
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {"checkpoints", "action_items", "checkpoints_no_update",
                "checkpoints_no_delete", "idx_actions_open"} <= names
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


# --- free_only ---------------------------------------------------------------

def free_provider(client, **extra):
    body = {"label": "or", "kind": "openrouter", "default_model": "openrouter/free",
            "api_key": KEY, "free_only": True, **extra}
    return client.post("/providers", json=body, headers=DASH)


def test_free_only_validates_at_provider_create_and_update(env):
    app, client, _ = env
    assert free_provider(client).status_code == 201
    assert free_provider(client, default_model="meta/llama:free").json()["free_only"] is True
    assert free_provider(client, default_model="meta/llama").status_code == 422
    assert free_provider(client, kind="groq", default_model="m").status_code == 422
    pid = free_provider(client).json()["provider_id"]
    patch = lambda **b: client.patch(f"/providers/{pid}", json=b, headers=DASH)  # noqa: E731
    assert patch(default_model="paid/model").status_code == 422
    assert patch(default_model="paid/model:free").status_code == 200
    open_pid = provider(client, kind="openrouter", default_model="paid/model")
    assert client.patch(f"/providers/{open_pid}", json={"free_only": True},
                        headers=DASH).status_code == 422
    assert client.patch(f"/providers/{open_pid}", json={"free_only": True,
                        "default_model": "x/y:free"}, headers=DASH).status_code == 200


def test_free_only_blocks_paid_models_at_task_creation_and_runtime_default(env):
    app, client, _ = env
    pid = free_provider(client).json()["provider_id"]
    run_id = run(client, provider_id=pid)["run_id"]
    assert add(client, run_id, payload={"prompt": "p", "model": "paid/model"}).status_code == 422
    assert add(client, run_id, payload={"prompt": "p", "model": "paid/model:free"}
               ).status_code == 201
    assert add(client, run_id).json()["model"] == "openrouter/free"
    assert config(client, pid, default_model="paid/model").status_code == 422
    assert client.post("/runs", json={"topic": "x", "provider_id": pid, "role_routing": {
        "developer": {"provider_id": pid, "model": "paid/model"}}}, headers=DASH
    ).status_code == 422


def test_free_only_is_checked_again_when_the_task_runs(env):
    app, client, cloud = env
    pid = provider(client, kind="openrouter", default_model="openrouter/free")
    run_id = run(client, provider_id=pid)["run_id"]
    task_id = add(client, run_id, payload={"prompt": "p", "model": "paid/model"}
                  ).json()["task_id"]  # Allowed: the policy was off.
    assert client.patch(f"/providers/{pid}", json={"free_only": True},
                        headers=DASH).status_code == 200
    step(app)
    assert get(client, f"/tasks/{task_id}")["status"] == "failed"
    assert cloud.requests == []  # Never reached the provider.
    with app.state.db.transaction() as conn:
        reasons = " ".join(r["data"] for r in conn.execute(
            "SELECT data FROM events WHERE type = 'task.failed'"))
    assert "free_only" in reasons


def test_free_only_trims_the_live_model_list(env):
    app, client, _ = env
    pid = free_provider(client).json()["provider_id"]
    app.state.provider_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={
        "data": [{"id": "a/b:free"}, {"id": "a/paid"}, {"id": "openrouter/free"}]}))
    body = client.get(f"/providers/{pid}/models", headers=DASH).json()
    assert body["models"] == ["a/b:free", "openrouter/free"]
