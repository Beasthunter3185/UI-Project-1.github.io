"""Removing runs: hidden and stopped, history kept, and restorable."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from test_chain import by_role
from test_cloud_routing import env, get, provider, run, step  # noqa: F401 (env is a fixture)
from test_fanout import submit
from test_hierarchy import pc, post

ROOT = Path(__file__).resolve().parents[1]


def send(client, verb, *ids, code=204):
    reply = client.post(f"/runs/{verb}", json={"run_ids": list(ids)}, headers=DASH)
    assert reply.status_code == code, reply.text


def ids(client, query=""):
    return {r["run_id"] for r in get(client, f"/runs{query}")}


def claim(client):
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()


def blocked(app, client, cloud, pid):
    run_id = post(client, provider_id=pid).json()["run_id"]
    cloud.script = [404]
    step(app)
    return run_id


def test_blocked_runs_can_be_listed_removed_and_restored(env):
    app, client, cloud = env
    pid = provider(client)
    a, b = blocked(app, client, cloud, pid), blocked(app, client, cloud, pid)
    keep = post(client).json()["run_id"]
    assert ids(client, "?stage=BLOCKED") == {a, b}
    before = get(client, f"/runs/{a}/checkpoints")
    send(client, "remove", a, b)
    send(client, "remove", a)  # Again is harmless.
    assert ids(client) == {keep} and ids(client, "?stage=BLOCKED") == set()
    assert ids(client, "?removed=true") == {a, b}
    found = get(client, f"/runs/{a}")  # The history is still there.
    assert found["stage"] == "BLOCKED" and found["removed_at"] and len(found["tasks"]) == 1
    assert get(client, f"/runs/{a}/checkpoints") == before
    assert client.post(f"/runs/{a}/unblock", json={}, headers=DASH).status_code == 409
    send(client, "restore", a)
    assert ids(client, "?stage=BLOCKED") == {a}  # Restoring does not unblock.
    assert client.post(f"/runs/{a}/unblock", json={}, headers=DASH).status_code == 200


def test_an_unknown_run_changes_nothing(env):
    _, client, _ = env
    run_id = post(client).json()["run_id"]
    send(client, "remove", run_id, "nope", code=404)
    assert ids(client) == {run_id}
    send(client, "remove", code=422)
    assert client.post("/runs/remove", json={"run_ids": [run_id]}, headers=WORKER).status_code in (401, 403)


def test_removing_stops_a_worker_and_queued_tasks(env):
    _, client, _ = env
    pc(client)
    run_id = post(client).json()["run_id"]
    held = claim(client)
    send(client, "remove", run_id)
    beat = client.post("/nodes/pc/heartbeat", json={"lease_ids": [held["lease"]["lease_id"]]}, headers=WORKER)
    assert beat.json()["active_lease_ids"] == []  # The worker stops the job.
    late = client.post(f"/tasks/{held['task']['task_id']}/verdict", headers=WORKER, json={
        "node_id": "pc", "lease_id": held["lease"]["lease_id"], "verdict": "PASS"})
    assert late.status_code == 409 and claim(client)["task"] is None
    task = {"topic": "t", "run_id": run_id, "payload": {"prompt": "p"}}
    assert client.post("/tasks", json=task, headers=DASH).status_code == 409
    send(client, "restore", run_id)
    assert claim(client)["task"]["task_id"] == held["task"]["task_id"]


def test_removing_stops_queued_cloud_tasks(env):
    app, client, cloud = env
    run_id = post(client, provider_id=provider(client)).json()["run_id"]
    send(client, "remove", run_id)
    assert step(app) is False and cloud.requests == []
    assert by_role(client, run_id, "developer")[0]["status"] == "queued"


def test_alerts_close_and_a_pending_plan_comes_back(env):
    _, client, _ = env
    run_id = run(client)["run_id"]
    submit(client, run_id)
    assert len(get(client, "/action-items")) == 1
    send(client, "remove", run_id)
    assert get(client, "/action-items") == []
    approve = f"/runs/{run_id}/loop-schema/approve"
    assert client.post(approve, headers=DASH).status_code == 409
    send(client, "restore", run_id)
    assert [i["trigger"] for i in get(client, "/action-items")] == ["schema_needs_approval"]
    assert client.post(approve, headers=DASH).status_code == 200


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_question_names_what_goes():
    def ask(runs):
        code = f"console.log(require({json.dumps(str(ROOT / 'dashboard' / 'cleanup.js'))}).removeQuestion({json.dumps(runs)}))"
        return subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, timeout=30).stdout
    stuck = {"topic": "Old run", "stage": "BLOCKED", "status": "needs_review"}
    assert 'Remove "Old run"?' in ask([stuck]) and "stops" not in ask([stuck])
    assert "stops" in ask([{**stuck, "stage": "RUN", "status": "running"}])
    assert "these 7 runs" in ask([stuck] * 7) and "and 2 more" in ask([stuck] * 7)
