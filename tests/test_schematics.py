"""Schematic sessions: storage, generation, privacy and the v14 upgrade."""
import asyncio
import sqlite3

import pytest
from conftest import DASH, WORKER
from test_cloud_routing import KEY, env, get, provider, step  # noqa: F401 (env is a fixture)

from coordinator import db, schematic_planner
from coordinator.main import create_app

PLAN = {"summary": "Add CSV", "open_questions": [], "parts": [
    {"id": "api", "goal": "Add the export", "files": ["app/export.py"], "checks": ["pytest"],
     "invariants": ["Old URLs keep working"], "risks": ["Large files"]},
    {"id": "docs", "goal": "Document it", "depends_on": ["api"], "roles": ["developer"]}]}


def call(client, method, path, body=None, code=None):
    reply = client.request(method, path, json=body, headers=DASH)
    assert code is None or reply.status_code == code, reply.text
    return reply.json()


def session(client, plan=PLAN, **extra):
    sid = call(client, "POST", "/schematics", {"title": "CSV export", **extra}, 201)["session_id"]
    if plan:
        call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 0, "draft": plan}, 200)
    return sid


def planner(client, *entries, role="planner"):
    call(client, "PATCH", "/config", {"role_models": {role: list(entries)}}, 200)


def generate(client, sid, mode="chat", code=202):
    return call(client, "POST", f"/schematics/{sid}/generate", {"mode": mode}, code)


def plan_step(app):
    return asyncio.run(schematic_planner.run_once(app))


def last(client, sid):
    return get(client, f"/schematics/{sid}")["messages"][-1]


def ready(client):
    pid = provider(client)
    planner(client, {"provider_id": pid})
    return pid


def counts(app):
    with app.state.db.transaction() as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("runs", "tasks", "leases"))


def test_sessions_survive_a_restart_and_a_pending_reply_does_not(env, tmp_path):
    app, client, cloud = env
    ready(client)
    sid = session(client)
    call(client, "POST", f"/schematics/{sid}/messages", {"content": "Keep it small"}, 201)
    generate(client, sid)
    from fastapi.testclient import TestClient
    again = TestClient(create_app(app.state.settings, db_path=tmp_path / "state.db",
                                  runs_root=tmp_path / "runs"))
    found = get(again, f"/schematics/{sid}")
    assert found["latest_version"] == 1 and found["draft"]["draft"]["parts"][0]["id"] == "api"
    assert [(m["content"], m["status"]) for m in found["messages"]] == [
        ("Keep it small", "done"), ("", "failed")]
    assert "restarted" in found["messages"][1]["reason"] and cloud.requests == []


def test_history_cannot_be_rewritten(env):
    app, client, _ = env
    sid = session(client)
    call(client, "POST", f"/schematics/{sid}/messages", {"content": "x"}, 201)
    for sql in ("UPDATE schematic_messages SET content = 'y'", "DELETE FROM schematic_messages",
                "UPDATE schematic_drafts SET document = '{}'", "DELETE FROM schematic_drafts"):
        with pytest.raises(sqlite3.IntegrityError), app.state.db.transaction() as conn:
            conn.execute(sql)


def test_a_stale_draft_is_refused(env):
    _, client, _ = env
    sid = session(client)
    body = {"base_version": 0, "draft": PLAN}
    assert "version 1" in call(client, "PUT", f"/schematics/{sid}/draft", body, 409)["detail"]
    call(client, "PUT", f"/schematics/{sid}/draft", {**body, "base_version": 1}, 200)


@pytest.mark.parametrize("change", [
    {"id": "Bad Id"}, {"files": ["/etc/passwd"]}, {"files": ["../x"]}, {"files": ["C:/x"]},
    {"files": ["a\\b"]}, {"files": [".git/config"]}, {"checks": ["rm -rf"]}, {"depends_on": ["nope"]},
    {"depends_on": ["api"]}, {"roles": ["tester"]}, {"command": "x"}])
def test_bad_parts_are_refused_without_echo(env, change):
    _, client, _ = env
    sid = session(client, plan=None)
    plan = {"parts": [{**PLAN["parts"][0], **change}]}
    reply = client.put(f"/schematics/{sid}/draft", json={"base_version": 0, "draft": plan}, headers=DASH)
    assert reply.status_code == 422 and "input" not in reply.json()["detail"][0]


def test_keys_never_reach_storage(env, tmp_path):
    app, client, cloud = env
    ready(client)
    sid = session(client, {"parts": [{"id": "a", "goal": f"use {KEY}"}]})
    generate(client, sid), plan_step(app)  # The coordinator has now seen the key.
    call(client, "POST", f"/schematics/{sid}/messages", {"content": f"my key is {KEY}"}, 201)
    generate(client, sid)
    cloud.script = [f"you said {KEY}"]
    plan_step(app)
    call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 1, "draft": {
        "parts": [{"id": "a", "goal": f"use {KEY}"}]}}, 200)
    texts = [client.get(p, headers=DASH).text for p in (f"/schematics/{sid}", "/config", "/schematics")]
    assert "[redacted]" in texts[0] and all(KEY not in t for t in texts)
    assert "[redacted]" in last(client, sid)["content"]
    for path in tmp_path.rglob("state.db*"):
        assert KEY.encode() not in path.read_bytes()


def test_only_the_dashboard_token_opens_schematics(env):
    _, client, _ = env
    for path in ("/schematics", "/config"):
        assert client.get(path, headers=WORKER).status_code == 403 or \
            client.get(path, headers=WORKER).status_code == 401
        assert client.get(path).status_code == 401


def test_v13_database_upgrades_with_its_data(tmp_path):
    path = tmp_path / "old.db"
    db.Database(path)
    raw = sqlite3.connect(path)
    for table in ("schematic_messages", "schematic_drafts", "schematic_sessions", "app_config"):
        raw.execute(f"DROP TABLE {table}")
    raw.execute("INSERT INTO runs (run_id, topic, topic_slug, stage, status, max_retries, spec, run_dir, created_at, updated_at) "
                "VALUES ('r1', 't', 't', 'RUN', 'running', 2, '{}', 'd', 1, 1)")
    raw.execute("INSERT INTO tasks (task_id, topic, payload, stage, status, created_at, run_id, role) "
                "VALUES ('t1', 't', '{\"prompt\": \"p\"}', 'FAN_OUT', 'queued', 1, 'r1', 'developer')")
    before = [list(raw.execute(f"SELECT * FROM {t}")) for t in ("runs", "tasks")]
    raw.execute("PRAGMA user_version = 13")
    raw.commit(), raw.close()
    for _ in range(2):
        store = db.Database(path)
    with store.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 17
        assert [[tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in ("runs", "tasks")] == before
        assert conn.execute("SELECT COUNT(*) FROM schematic_sessions").fetchone()[0] == 0
