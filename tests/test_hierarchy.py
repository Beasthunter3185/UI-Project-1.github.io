"""Ordered model lists per role: validation, falling back, and what never happens."""
import json

from conftest import DASH, WORKER
from test_chain import by_role
from test_cloud_routing import env, get, provider, run, step  # noqa: F401 (env is a fixture)
from test_swarm_loop import FakeRunner, work

from coordinator import hierarchy, runtime_keys


def post(client, **extra):
    return client.post("/runs", json={"topic": "Build it", **extra}, headers=DASH)


def dev(client, run_id):
    return by_role(client, run_id, "developer")[0]


def pc(client, enabled=True):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.patch("/nodes/pc/roles", json={"roles": ["developer", "tester", "contrarian"]}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": enabled}, headers=DASH)


def events(app, kind="task.model_changed"):
    with app.state.db.transaction() as conn:
        return [json.loads(r["data"]) for r in conn.execute(
            "SELECT data FROM events WHERE type = ? ORDER BY id", (kind,))]


def pair(client, **extra):
    a, b = provider(client, label="a"), provider(client, label="b", kind="gemini", **extra)
    return a, b


def test_a_retired_model_moves_to_the_next_one_without_a_retry(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, max_retries=0, chain_reviews=False, role_models={"developer": [
        {"provider_id": a, "model": "gone"}, {"provider_id": a, "model": "also-gone"},
        {"provider_id": b}]}).json()["run_id"]
    assert (dev(client, run_id)["provider_id"], dev(client, run_id)["model"]) == (a, "gone")
    cloud.script = [404, 400, "the answer"]
    while step(app):
        pass
    task = dev(client, run_id)
    assert (task["provider_id"], task["status"], task["verdict"]) == (b, "done", "PASS")
    assert "model" not in task["payload"] and set(task["payload"]) == {"prompt"}
    assert [e["to_model"] for e in events(app)] == ["also-gone", "llama-3.1-8b"]
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_the_end_of_the_list_blocks_as_before(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, role_models={"developer": [{"provider_id": a}, {"provider_id": b}]}).json()["run_id"]
    cloud.script = [404, 404]
    while step(app):
        pass
    assert len(cloud.requests) == 2 and get(client, f"/runs/{run_id}")["stage"] == "BLOCKED"
    # unblock still needs its {} body, and starts from the top of the list.
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).status_code == 200
    assert dev(client, run_id)["provider_id"] == a


def test_a_429_uses_the_next_model_and_queued_tasks_follow(env):
    app, client, cloud = env
    a, b = pair(client)
    lists = {"developer": [{"provider_id": a}, {"provider_id": b}]}
    first = post(client, chain_reviews=False, role_models=lists).json()["run_id"]
    second = post(client, chain_reviews=False, role_models=lists).json()["run_id"]
    alone = post(client, chain_reviews=False, provider_id=a).json()["run_id"]
    cloud.script = [429, "one", "two"]
    while step(app):
        pass
    assert len(cloud.requests) == 3  # a was asked once, never probed by the second task.
    assert [dev(client, r)["provider_id"] for r in (first, second)] == [b, b]
    assert (dev(client, alone)["provider_id"], dev(client, alone)["status"]) == (a, "queued")


def test_a_429_at_the_end_of_the_list_waits(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, max_retries=0, role_models={"developer": [
        {"provider_id": a}, {"provider_id": b}, {"provider_id": "ollama"}]}).json()["run_id"]
    cloud.script = [429, 429]
    while step(app):
        pass
    # The PC is off, so waiting out the cooldown beats waiting for the PC.
    task = dev(client, run_id)
    assert (task["provider_id"], task["status"], len(cloud.requests)) == (b, "queued", 2)


def test_outages_and_empty_answers_move_on(env):
    app, client, cloud = env
    a, b = pair(client)
    lists = {"developer": [{"provider_id": a}, {"provider_id": b}]}
    for script in ([503, 503, 503, "fine"], ["", "fine"]):
        run_id = post(client, max_retries=0, chain_reviews=False, role_models=lists).json()["run_id"]
        cloud.script = list(script)
        while step(app):
            pass
        assert (dev(client, run_id)["provider_id"], dev(client, run_id)["status"]) == (b, "done")


def test_a_bad_answer_is_not_a_reason_to_change_model(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, role_models={
        "developer": [{"provider_id": a}, {"provider_id": b}],
        "tester": [{"provider_id": b}, {"provider_id": a}]}).json()["run_id"]
    cloud.script = ["draft", "Weak.\nVERDICT: FAIL"]
    step(app), step(app)
    assert dev(client, run_id)["provider_id"] == a and events(app) == []


def test_local_first_then_cloud_and_back(env, tmp_path):
    app, client, cloud = env
    a = provider(client)
    lists = {"developer": [{"provider_id": "ollama", "model": "qwen"}, {"provider_id": a}]}
    # No PC is on, so the cloud entry is used at once.
    off = post(client, chain_reviews=False, role_models=lists).json()["run_id"]
    assert dev(client, off)["provider_id"] == a
    step(app)
    pc(client)
    on = post(client, chain_reviews=False, max_retries=0, role_models=lists).json()["run_id"]
    task = dev(client, on)
    assert (task["provider_id"], task["model"], task["payload"]["model"]) == (None, "qwen", "qwen")
    # The model is not installed there: the worker reports a failure and the next one runs.
    claimed = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    reply = client.post(f"/tasks/{task['task_id']}/fail", headers=WORKER, json={
        "node_id": "pc", "lease_id": claimed["lease"]["lease_id"], "reason": "model 'qwen' not found"})
    assert (reply.json()["provider_id"], reply.json()["status"]) == (a, "queued")
    assert "model" not in reply.json()["payload"]
    # The old lease is gone.
    again = client.post(f"/tasks/{task['task_id']}/fail", headers=WORKER, json={
        "node_id": "pc", "lease_id": claimed["lease"]["lease_id"]})
    assert again.status_code == 409


def test_cloud_first_falls_back_to_the_pc(env, tmp_path):
    app, client, cloud = env
    a = provider(client)
    pc(client)
    run_id = post(client, chain_reviews=False, role_models={"developer": [
        {"provider_id": a}, {"provider_id": "ollama", "model": "qwen"}]}).json()["run_id"]
    cloud.script = [404]
    step(app)
    assert dev(client, run_id)["provider_id"] is None
    work(app, tmp_path, runner=FakeRunner("local answer"))
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_a_lost_key_moves_on(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, chain_reviews=False, role_models={
        "developer": [{"provider_id": a}, {"provider_id": b}]}).json()["run_id"]
    with app.state.db.transaction() as conn:  # Like a restart that wiped a memory-only key.
        conn.execute("UPDATE providers SET api_key_enc = '' WHERE provider_id = ?", (a,))
    step(app)
    assert dev(client, run_id)["provider_id"] == b


def test_disabling_a_provider_moves_only_listed_tasks(env):
    app, client, cloud = env
    a, b = pair(client)
    listed = post(client, role_models={"developer": [{"provider_id": a}, {"provider_id": b}]}).json()["run_id"]
    plain = post(client, provider_id=a).json()["run_id"]
    client.patch(f"/providers/{a}", json={"enabled": False}, headers=DASH)
    with app.state.db.transaction() as conn:
        assert hierarchy.unstick(conn) == 1
    assert (dev(client, listed)["provider_id"], dev(client, plain)["provider_id"]) == (b, a)


def test_sub_loops_use_the_runs_list_or_their_own(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, auto_fan_out=False, role_models={
        "developer": [{"provider_id": a}], "tester": [{"provider_id": a}]}).json()["run_id"]
    schema = {"run_id": run_id, "requires_approval": False, "sub_loops": [
        {"sub_loop_id": "api", "goal": "g", "roles": ["developer", "tester"]},
        {"sub_loop_id": "docs", "goal": "g", "roles": ["developer", "tester"],
         "role_models": {"tester": [{"provider_id": b, "model": "gone"}, {"provider_id": b}]}}]}
    assert client.post(f"/runs/{run_id}/loop-schema", json=schema, headers=DASH).status_code == 201
    step(app), step(app)
    testers = {t["payload"]["sub_loop_id"]: t for t in by_role(client, run_id, "tester")}
    assert (testers["api"]["provider_id"], testers["docs"]["provider_id"]) == (a, b)
    cloud.script = ["VERDICT: PASS", 404, "VERDICT: PASS"]
    while step(app):
        pass
    docs = next(t for t in by_role(client, run_id, "tester") if t["payload"]["sub_loop_id"] == "docs")
    assert docs["status"] == "done" and "role_models" not in docs["payload"]
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_a_task_with_its_own_route_is_never_moved(env):
    app, client, cloud = env
    a, b = pair(client)
    run_id = post(client, auto_fan_out=False, role_models={
        "developer": [{"provider_id": a}, {"provider_id": b}]}).json()["run_id"]
    body = {"topic": "t", "run_id": run_id, "role": "developer", "provider_id": a,
            "payload": {"prompt": "p", "model": "mine"}}
    client.post("/tasks", json=body, headers=DASH)
    cloud.script = [404]
    step(app)
    assert (dev(client, run_id)["model"], dev(client, run_id)["status"]) == ("mine", "failed")
    assert runtime_keys.source({"provider_id": "x", "api_key_enc": "", "kind": "groq"}) == "none"
