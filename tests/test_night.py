"""One loop at a time, and work that goes on when the PC, the network or the worker drops out."""
import time

from conftest import DASH, WORKER
from fastapi.testclient import TestClient
from repo_helpers import detail, enable, make_repo, register, repo_run
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_tab import js
from test_schematics import call

from coordinator import leases, reassign
from coordinator.main import create_app

ROLES = ("developer", "tester", "contrarian", "planner")


def sql(app, text, *args):
    with app.state.db.transaction() as conn:
        return conn.execute(text, args).fetchall()


def age(app, seconds):
    """As if this much time had passed for leases, nodes and waiting work."""
    sql(app, "UPDATE leases SET expires_at = expires_at - ?", seconds)
    sql(app, "UPDATE nodes SET last_seen = last_seen - ?", seconds)
    sql(app, "UPDATE tasks SET no_worker_since = no_worker_since - ?", seconds)


def sweep(app):
    with app.state.db.transaction() as conn:
        leases.expire_stale(conn)
        return reassign.sweep(conn)


def run(client, topic="t", **body):
    return call(client, "POST", "/runs", {"topic": topic, **body}, 201)["run_id"]


def claim(client, node="pc"):
    return client.post("/tasks/claim", json={"node_id": node}, headers=WORKER).json()


def finish(client, held, verdict="PASS", node="pc", critique=""):
    path, lease = f"/tasks/{held['task']['task_id']}", {"node_id": node, "lease_id": held["lease"]["lease_id"]}
    stages = ("ISOLATE", "RUN", "GOVERN")
    for stage in stages:
        assert client.post(path + "/advance", json={**lease, "to_stage": stage}, headers=WORKER).status_code == 200
    client.post(path + "/verdict", json={**lease, "verdict": verdict, "critique": critique}, headers=WORKER)
    if verdict == "PASS":
        for stage in ("TRACE", "REACH"):
            assert client.post(path + "/advance", json={**lease, "to_stage": stage}, headers=WORKER).status_code == 200


# --- one loop at a time -------------------------------------------------------

def test_a_part_is_finished_before_the_next_run_gets_a_turn(env):
    app, client, _ = env
    enable(client, roles=ROLES)
    first, second = run(client, "one"), run(client, "two")
    seen, rejected = [], False
    while (held := claim(client))["task"]:
        task = held["task"]
        seen.append((task["run_id"], task["role"]))
        fail = task["role"] == "tester" and not rejected
        rejected = rejected or fail
        finish(client, held, "FAIL" if fail else "PASS", critique="wrong" if fail else "")
    loop = ["developer", "tester"]
    assert seen == [(first, r) for r in loop * 2 + ["contrarian"]] + [(second, r) for r in loop + ["contrarian"]]


def test_plan_replies_come_first_and_runs_take_turns(env):
    app, client, _ = env
    enable(client, roles=ROLES)
    first, second = run(client, "one", chain_reviews=False), run(client, "two", chain_reviews=False)
    for run_id in (first, second):
        call(client, "POST", "/tasks", {"topic": "more", "payload": {"prompt": "p"}, "run_id": run_id, "role": "developer"}, 201)
    call(client, "POST", "/tasks", {"topic": "chat", "payload": {"prompt": "p"}, "role": "planner"}, 201)
    seen = []
    while (held := claim(client))["task"]:
        seen.append(held["task"]["run_id"])
        finish(client, held)
    assert seen == [None, first, second, first, second]


# --- restarts -----------------------------------------------------------------

def test_compute_comes_back_only_while_allowed(env):
    app, client, _ = env
    beat = lambda: client.post("/nodes/pc/heartbeat", json={"lease_ids": []}, headers=WORKER).json()["compute_enabled"]
    restart = lambda: client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER).json()["compute_enabled"]
    enable(client)
    assert restart() is False and beat() is False  # As before without permission.
    call(client, "POST", "/nodes/pc/overnight", {"hours": 8}, 409)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    call(client, "POST", "/nodes/pc/overnight", {"hours": 25}, 422)
    assert client.post("/nodes/pc/overnight", json={"hours": 8}, headers=WORKER).status_code == 403
    until = call(client, "POST", "/nodes/pc/overnight", {"hours": 8}, 200)["resume_until"]
    assert 0 < until - time.time() - 8 * 3600 + 5 < 10
    assert restart() is False and beat() is True  # Registering itself still answers OFF.
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert beat() is False and get(client, "/nodes")[0]["resume_until"] is None  # Off means off.
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    call(client, "POST", "/nodes/pc/overnight", {"hours": 1}, 200)
    sql(app, "UPDATE nodes SET resume_until = 1")
    assert restart() is False and beat() is False  # The hours are over.


def test_a_task_that_crashes_the_worker_waits_but_a_lost_connection_does_not_count(env):
    app, client, _ = env
    enable(client)
    run(client, chain_reviews=False)
    for _ in range(3):  # Lost connections: the task is there again at once.
        assert claim(client)["task"]
        age(app, 61)
    for expected in (None, 60, 120, 240):  # Crashes: found by the lease, then the worker registers.
        assert claim(client)["task"]
        age(app, 61)
        enable(client)
        row = sql(app, "SELECT * FROM tasks")[0]
        assert row["status"] == "queued" and row["failures"] == 0
        assert (row["not_before"] and round((row["not_before"] - time.time()) / 5) * 5) == expected
        if expected:
            assert claim(client)["task"] is None
            sql(app, "UPDATE tasks SET not_before = ?", time.time() - 1)


# --- the PC is gone for longer ------------------------------------------------

def test_waiting_work_moves_down_its_own_list_after_ten_minutes(env):
    app, client, cloud = env
    pid = provider(client)
    enable(client, roles=ROLES)
    listed = run(client, "listed", role_models={"developer": [{"provider_id": "ollama"}, {"provider_id": pid}]}, chain_reviews=False)
    plain = run(client, "plain", chain_reviews=False)
    sweep(app)
    assert get(client, "/nodes/waiting") == []
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert sweep(app) == 0
    found = {w["run_id"]: w for w in get(client, "/nodes/waiting")}
    assert found[listed]["moves_at"] == found[listed]["since"] + 600 and found[plain]["moves_at"] is None
    age(app, 590)
    assert sweep(app) == 0
    age(app, 20)
    assert sweep(app) == 1 and sweep(app) == 0
    task = detail(client, listed)["tasks"][0]
    assert task["provider_id"] == pid and sql(app, "SELECT MAX(failures) FROM tasks")[0][0] == 0
    assert detail(client, plain)["tasks"][0]["provider_id"] is None
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    client.post("/nodes/pc/heartbeat", json={"lease_ids": []}, headers=WORKER)
    sweep(app)
    assert get(client, "/nodes/waiting") == []  # The clock starts again next time.


def test_repo_work_stays_on_the_pc_and_reviews_need_consent(env, tmp_path):
    app, client, cloud = env
    pid = provider(client)
    make_repo(tmp_path / "repos")
    rid = register(client)
    both = [{"provider_id": "ollama"}, {"provider_id": pid}]
    call(client, "POST", "/runs", {"topic": "x", "repo_id": rid, "stop_hook_policy": {"checks": [{"name": "pytest"}]},
                                   "role_models": {"tester": both}}, 422)  # Not even in a list.
    repo_run(client, rid)
    sweep(app), age(app, 5000), sweep(app)
    assert [w["moves_at"] for w in get(client, "/nodes/waiting")] == [None]
    assert sql(app, "SELECT provider_id FROM tasks")[0][0] is None and cloud.requests == []


def test_another_pc_takes_over_only_unfinished_repo_runs(env, tmp_path):
    app, client, _ = env
    make_repo(tmp_path / "repos")
    enable(client), enable(client, "spare")
    run_id = repo_run(client, register(client))
    ask = lambda node: client.post("/tasks/claim", json={"node_id": node, "repos": ["demo"]}, headers=WORKER).json()["task"]
    pinned = lambda: sql(app, "SELECT repo_node_id FROM runs")[0][0]
    assert ask("pc") and pinned() == "pc"
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    sweep(app)
    assert ask("spare") is None
    age(app, 601)
    enable(client, "spare")
    sql(app, "UPDATE tasks SET status = 'done'")
    sql(app, "INSERT INTO tasks (task_id, topic, payload, stage, status, created_at, run_id, role, repo_id, no_worker_since) "
             "SELECT 'next', 't', '{}', 'FAN_OUT', 'queued', 1, run_id, role, repo_id, 1 FROM tasks")
    sweep(app)
    assert pinned() == "pc"  # Its verified branch exists only there.
    sql(app, "UPDATE tasks SET status = 'queued'")
    sweep(app)
    assert pinned() is None and ask("spare") and detail(client, run_id)["stage"] != "BLOCKED"


def test_a_coordinator_restart_keeps_everything(env, tmp_path):
    app, client, _ = env
    enable(client)
    call(client, "POST", "/nodes/pc/overnight", {"hours": 8}, 200)
    run(client, chain_reviews=False)
    held = claim(client)
    again = create_app(app.state.settings, app.state.db.path, app.state.runs_root)
    finish(TestClient(again), held)  # The lease is in the database, so the worker carries on.
    assert get(client, "/nodes")[0]["resume_until"] and sql(app, "SELECT status FROM tasks")[0][0] == "done"


def test_the_page_says_what_waits():
    say = js("nodes.js", '[{since: 0, moves_at: null}, {since: 0, moves_at: 601, role: "tester"}, {since: 0, moves_at: 5}]'
                         '.map((w) => M.waitingText(w, 60))')
    assert "Waits until a PC is on." in say[0] and "in 10 min" in say[1] and say[2].endswith("Moving to a cloud model.")
