"""Shared pool caps, per-provider rpm and 429 backoff. Temp DB only."""
import time

from conftest import DASH, WORKER
from test_cloud_routing import add, env, get, provider, run, step  # noqa: F401
from test_swarm_loop import FakeRunner, work

from coordinator import limits

ROLES = ["developer", "tester", "contrarian"]


def node(client, name="pc"):
    client.post("/nodes/register", json={"node_id": name}, headers=WORKER)
    client.patch(f"/nodes/{name}/roles", json={"roles": ROLES}, headers=DASH)
    client.post(f"/nodes/{name}/compute", json={"enabled": True}, headers=DASH)


def claim(client, name="pc"):
    return client.post("/tasks/claim", json={"node_id": name}, headers=WORKER).json()


def local_run(client):
    return client.post("/runs", json={"topic": "t", "auto_fan_out": False,
                       "preferred_backend": "ollama"}, headers=DASH).json()["run_id"]


def add_local(client, run_id, role):
    body = {"topic": role, "run_id": run_id, "role": role, "payload": {"prompt": "p"}}
    return client.post("/tasks", json=body, headers=DASH).json()["task_id"]


def state(app, pid):
    return app.state.limits._state[pid]


# --- pools -----------------------------------------------------------------

def test_contrarian_pool_is_shared_across_runs_and_nodes(env):
    app, client, _ = env
    limits.configure(planner=1, contrarian=1)
    node(client), node(client, "pc2")
    first = add_local(client, local_run(client), "contrarian")
    second = add_local(client, local_run(client), "contrarian")
    developer = add_local(client, local_run(client), "developer")
    got = claim(client)
    assert got["task"]["task_id"] == first            # The one slot.
    other = claim(client, "pc2")["task"]
    assert other["task_id"] == developer              # Contrarian is full; developer still runs.
    assert claim(client, "pc2")["task"] is None       # The second contrarian waits.
    assert get(client, f"/tasks/{second}")["status"] == "queued"
    reply = get(client, "/limits")
    assert abs(reply["now"] - time.time()) < 5  # The dashboard counts cooldowns from this.
    pools = reply["pools"]
    assert pools["contrarian"] == {"cap": 1, "in_use": 1}
    # The slot frees when the holder's lease lapses: a contrarian is claimable again.
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = 0 WHERE task_id = ?", (first,))
    freed = claim(client, "pc2")["task"]
    assert freed is not None and freed["role"] == "contrarian"


def test_pool_cap_two_lets_two_contrarians_run(env):
    _, client, _ = env
    limits.configure(planner=1, contrarian=2)
    node(client), node(client, "pc2")
    ids = {add_local(client, local_run(client), "contrarian") for _ in range(3)}
    taken = {claim(client)["task"]["task_id"], claim(client, "pc2")["task"]["task_id"]}
    assert taken <= ids and len(taken) == 2
    node(client, "pc3")
    assert claim(client, "pc3")["task"] is None


def test_cloud_runner_respects_the_contrarian_pool(env):
    app, client, cloud = env
    limits.configure(planner=1, contrarian=1)
    node(client)
    pid = provider(client)
    held = add_local(client, local_run(client), "contrarian")
    assert claim(client)["task"]["task_id"] == held  # A worker holds the only slot.
    run_id = run(client, provider_id=pid)["run_id"]
    task_id = add(client, run_id, role="contrarian").json()["task_id"]
    assert step(app) is False and cloud.requests == []
    assert get(client, f"/tasks/{task_id}")["status"] == "queued"


# --- 429 backoff, rpm, no storm --------------------------------------------

def test_a_429_pauses_the_provider_and_costs_nothing(env):
    app, client, cloud = env
    pid = provider(client)
    run_id = run(client, provider_id=pid, max_retries=0)["run_id"]
    first, second = add(client, run_id).json()["task_id"], add(client, run_id).json()["task_id"]
    cloud.script = [429]
    assert step(app) is True and len(cloud.requests) == 1       # One request, no in-call retry.
    assert state(app, pid)["until"] > 0 and state(app, pid)["streak"] == 1
    for _ in range(5):                                           # No storm: nothing is probed.
        assert step(app) is False
    assert len(cloud.requests) == 1
    for task_id in (first, second):
        task = get(client, f"/tasks/{task_id}")
        assert task["status"] == "queued" and task["verdict"] is None
    run_now = get(client, f"/runs/{run_id}")
    assert run_now["status"] != "needs_review" and run_now["stage"] != "BLOCKED"
    # After the cooldown one try succeeds and clears the backoff.
    app.state.limits.forget(pid)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE tasks SET not_before = 0")
    cloud.script = ["done"]
    assert step(app) is True and len(cloud.requests) == 2
    assert state(app, pid)["streak"] == 0 and state(app, pid)["until"] == 0.0


def test_retry_after_sets_the_cooldown_and_repeats_double(env):
    app, client, cloud = env
    pid = provider(client)
    add(client, run(client, provider_id=pid)["run_id"])
    cloud.script = [429]
    step(app)
    snap = get(client, "/limits")["providers"][0]
    assert snap["consecutive_429"] == 1 and snap["cooldown_until"] is not None
    import time as _t
    first = state(app, pid)["until"] - _t.time()
    assert limits.COOLDOWN_BASE - 2 <= first <= limits.COOLDOWN_BASE + 2
    until = app.state.limits.rate_limited(pid, 5)       # A smaller hint never shortens it.
    assert until >= state(app, pid)["until"] - 1e-6
    assert app.state.limits.rate_limited(pid, 99999) - _t.time() <= limits.COOLDOWN_CAP + 1


def test_rpm_caps_requests_in_the_window(env, monkeypatch):
    app, client, cloud = env
    pid = provider(client)
    assert client.patch(f"/providers/{pid}", json={"rpm": 2}, headers=DASH).json()["rpm"] == 2
    run_id = run(client, provider_id=pid)["run_id"]
    for _ in range(3):
        add(client, run_id)
    assert [step(app) for _ in range(3)] == [True, True, False]
    assert len(cloud.requests) == 2
    monkeypatch.setattr(limits, "WINDOW_SECONDS", 0.0)   # The window has passed.
    assert step(app) is True and len(cloud.requests) == 3


def test_rpm_validation_and_default(env):
    _, client, _ = env
    pid = provider(client)
    assert client.get("/providers", headers=DASH).json()[0]["rpm"] is None
    assert client.patch(f"/providers/{pid}", json={"rpm": 0}, headers=DASH).status_code == 422
    assert client.patch(f"/providers/{pid}", json={"rpm": None}, headers=DASH).status_code == 422
    assert get(client, "/limits")["providers"][0]["rpm"] == limits.DEFAULT_RPM["groq"]


def test_a_429_never_moves_the_task_to_another_provider(env):
    app, client, cloud = env
    legacy = provider(client, kind="openrouter", label="legacy", default_model="a/legacy")
    chosen = provider(client, kind="openrouter", label="current", default_model="a/current")
    run_id = run(client, provider_id=chosen)["run_id"]
    task_id = add(client, run_id).json()["task_id"]
    cloud.script = [429]
    step(app)
    for _ in range(4):
        assert step(app) is False
    assert get(client, f"/tasks/{task_id}")["provider_id"] == chosen
    assert len(cloud.requests) == 1 and state(app, chosen)["streak"] == 1
    assert legacy not in app.state.limits._state or state(app, legacy)["streak"] == 0


def test_unblock_still_needs_a_json_body(env):
    _, client, _ = env
    run_id = run(client)["run_id"]
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    # With {} the body is accepted; an unblocked run is then a 409, not a 422.
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).status_code == 409


def test_v9_database_gains_rpm_and_keeps_its_providers(tmp_path):
    from coordinator import migrate
    from coordinator.db import Database
    path = tmp_path / "v9.db"
    db = Database(path)
    with db.transaction() as conn:
        conn.execute("INSERT INTO providers (provider_id, label, kind, base_url, default_model, "
                     "api_key_enc, key_hint, allowed_roles, enabled, created_at, updated_at) "
                     "VALUES ('p1', 'Groq', 'groq', 'https://x/v1', 'm', '', '', '[]', 0, 1, 1)")
        conn.execute("ALTER TABLE providers DROP COLUMN rpm")
        conn.execute("PRAGMA user_version = 9")
    for _ in range(2):
        Database(path)
    with Database(path).transaction() as conn:
        row = conn.execute("SELECT * FROM providers").fetchone()
        assert (row["provider_id"], row["enabled"], row["rpm"]) == ("p1", 0, None)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 15
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
