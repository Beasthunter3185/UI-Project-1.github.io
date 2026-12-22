"""Token usage: storage, endpoints, routing guardrails and version compatibility."""
import json
import time

import httpx
import pytest
from conftest import DASH, WORKER
from test_cloud_routing import KEY, add, env, get, provider, run, step  # noqa: F401
from test_runs import new_run
from test_swarm_loop import FakeRunner, add_task, enable, work

from coordinator import migrate, usage_store
from coordinator.db import Database
from coordinator.usage import Completion, Usage

USAGE = Usage(input_tokens=7, output_tokens=60, duration_seconds=2, duration_source="backend")


def rows(app):
    with app.state.db.transaction() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM token_usage ORDER BY usage_id")]


def node(client):
    return get(client, "/nodes")[0]


# --- worker path -----------------------------------------------------------

def test_worker_usage_reaches_the_node(client, app, tmp_path):
    enable(client)
    task_id = add_task(client, new_run(client)["run_id"])
    assert (node(client)["tokens_per_sec"], node(client)["last_usage"]) == (None, None)
    work(app, tmp_path, runner=FakeRunner(Completion("answer", USAGE)))
    [row] = rows(app)
    assert (row["task_id"], row["node_id"], row["provider_id"], row["backend"], row["attempt"]) \
        == (task_id, "pc", None, "ollama", 1)
    shown = node(client)
    assert shown["tokens_per_sec"] == pytest.approx(2.0)  # 60 tokens over a 30 s window.
    assert (shown["last_usage"]["input_tokens"], shown["last_usage"]["output_tokens"]) == (7, 60)
    assert "lease_id" not in json.dumps(shown)
    with app.state.db.transaction() as conn:  # Time passes: back to null, never 0.
        conn.execute("UPDATE token_usage SET created_at = created_at - 31")
    assert node(client)["tokens_per_sec"] is None and node(client)["last_usage"]


def test_old_worker_reports_nothing_and_still_works(client, app, tmp_path):
    enable(client)
    task_id = add_task(client, new_run(client)["run_id"])
    work(app, tmp_path)  # A plain str, and no usage call.
    assert client.get(f"/tasks/{task_id}", headers=DASH).json()["status"] == "done"
    assert rows(app) == [] and node(client)["tokens_per_sec"] is None
    old = client.post("/nodes/pc/heartbeat", json={"lease_ids": []}, headers=WORKER)
    assert old.status_code == 200


def test_new_worker_survives_an_old_coordinator(client, app, tmp_path):
    enable(client)
    task_id = add_task(client, new_run(client)["run_id"])
    calls = []

    def without_endpoint(api):
        real = api._http.post

        async def post(path, **kwargs):
            if path.endswith("/usage"):
                calls.append(path)
                return httpx.Response(404, json={"detail": "Not Found"})
            return await real(path, **kwargs)
        api._http.post = post

    work(app, tmp_path, runner=FakeRunner(Completion("answer", USAGE)), tweak=without_endpoint)
    assert calls == [f"/tasks/{task_id}/usage"] and rows(app) == []
    assert client.get(f"/tasks/{task_id}", headers=DASH).json()["status"] == "done"


def test_usage_endpoint_checks(client, app):
    enable(client)
    task_id = add_task(client, new_run(client)["run_id"])
    lease = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()["lease"]
    good = {"node_id": "pc", "lease_id": lease["lease_id"], "output_tokens": 5}

    def send(headers=WORKER, **change):
        return client.post(f"/tasks/{task_id}/usage", json={**good, **change}, headers=headers).status_code

    assert send(headers=DASH) in (401, 403) and send(headers={}) in (401, 403)
    assert send(lease_id="wrong") == 409
    for bad in ({"output_tokens": -1}, {"node_id": "coordinator-cloud"}, {"provider_id": "x"},
                {"duration_seconds": -1}, {"duration_source": "guess"}):
        assert send(**bad) == 422, bad
    assert rows(app) == []
    assert send() == 204 and send(output_tokens=999) == 204  # A repeat is ignored.
    assert [r["output_tokens"] for r in rows(app)] == [5]
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert send() == 409


# --- cloud path, free_only and the legacy row --------------------------------

def reply_with(app, body, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], **body})
    app.state.provider_transport = httpx.MockTransport(handler)


def test_cloud_usage_reaches_the_provider(env):
    app, client, _ = env
    pid = provider(client)
    add(client, run(client)["run_id"], provider_id=pid)
    reply_with(app, {"usage": {"prompt_tokens": 11, "completion_tokens": 30}, "echo": KEY})
    assert step(app)
    [row] = rows(app)
    assert (row["provider_id"], row["backend"], row["input_tokens"], row["output_tokens"],
            row["duration_source"]) == (pid, "groq", 11, 30, "wall")
    assert KEY not in json.dumps(row)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE token_usage SET duration_seconds = 3")
    assert get(client, "/providers")[0]["tokens_per_sec"] == pytest.approx(1.0, abs=0.01)
    assert get(client, "/limits")["providers"][0]["tokens_per_sec"] == pytest.approx(1.0, abs=0.01)
    assert get(client, "/nodes") == []  # The internal cloud node stays hidden.


def test_cloud_reply_without_usage_is_null(env):
    app, client, _ = env
    task = add(client, run(client)["run_id"], provider_id=provider(client)).json()["task_id"]
    assert step(app)
    assert get(client, f"/tasks/{task}")["status"] == "done" and rows(app) == []
    assert get(client, "/providers")[0]["tokens_per_sec"] is None
    assert get(client, "/limits")["providers"][0]["tokens_per_sec"] is None


def test_a_recording_failure_does_not_cost_the_task(env, monkeypatch):
    app, client, _ = env
    task = add(client, run(client)["run_id"], provider_id=provider(client)).json()["task_id"]
    reply_with(app, {"usage": {"completion_tokens": 3}})
    monkeypatch.setattr(usage_store, "record", lambda *a: 1 / 0)
    assert step(app)
    assert get(client, f"/tasks/{task}")["status"] == "done"


def test_free_only_violation_sends_and_records_nothing(env):
    app, client, _ = env
    pid = provider(client, kind="openrouter", default_model="x/y:free", free_only=True)
    task = add(client, run(client)["run_id"], provider_id=pid).json()["task_id"]
    with app.state.db.transaction() as conn:  # A model changed behind the creation check.
        conn.execute("UPDATE tasks SET model = 'x/paid' WHERE task_id = ?", (task,))
    seen = []
    reply_with(app, {"usage": {"completion_tokens": 3}}, seen)
    step(app)
    assert seen == [] and rows(app) == []
    assert get(client, f"/tasks/{task}")["verdict"] == "BLOCK"


def test_disabled_legacy_openrouter_row_is_never_selected(env):
    app, client, _ = env
    legacy = provider(client, kind="openrouter", default_model="old/paid", label="legacy")
    done = add(client, run(client)["run_id"], provider_id=legacy).json()["task_id"]
    reply_with(app, {"usage": {"completion_tokens": 900}})
    assert step(app) and get(client, f"/tasks/{done}")["status"] == "done"  # It has fast history.
    held = add(client, run(client)["run_id"], provider_id=legacy).json()["task_id"]
    client.patch(f"/providers/{legacy}", json={"enabled": False}, headers=DASH)
    chosen = provider(client, kind="openrouter", default_model="x/y:free", free_only=True)
    # Older and faster, but disabled: only the free_only row may be picked.
    task = add(client, run(client)["run_id"], preferred_backend="openrouter").json()
    assert (task["provider_id"], task["model"]) == (chosen, "x/y:free")
    assert step(app) and not step(app)
    assert get(client, f"/tasks/{held}")["status"] == "queued"
    client.patch(f"/providers/{chosen}", json={"enabled": False}, headers=DASH)
    none = add(client, run(client)["run_id"], preferred_backend="openrouter")
    assert none.status_code == 422


# --- storage ---------------------------------------------------------------

def test_v11_database_gains_the_table_and_keeps_its_data(tmp_path):
    path = tmp_path / "v11.db"
    with Database(path).transaction() as conn:
        conn.execute("DROP TABLE token_usage")
        conn.execute("INSERT INTO nodes (node_id, hardware, last_seen) VALUES ('pc', '{}', 1)")
        conn.execute("PRAGMA user_version = 11")
    for _ in range(2):
        with Database(path).transaction() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 16
            assert conn.execute("SELECT COUNT(*) FROM token_usage").fetchone()[0] == 0
            assert conn.execute("SELECT node_id FROM nodes").fetchone()[0] == "pc"


def test_rows_are_pruned(client, app, monkeypatch):
    from coordinator import leases
    monkeypatch.setattr(usage_store, "KEEP_ROWS", 3)
    task_id = add_task(client, new_run(client)["run_id"])
    with app.state.db.transaction() as conn:
        task = leases.get_task(conn, task_id)
        for attempt in range(1, 7):
            usage_store.record(conn, task.model_copy(update={"attempt": attempt}), "pc", USAGE, time.time())
    assert [r["attempt"] for r in rows(app)] == [4, 5, 6]


def test_unblock_still_needs_a_json_body(client):
    run_id = new_run(client)["run_id"]
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).status_code == 409
