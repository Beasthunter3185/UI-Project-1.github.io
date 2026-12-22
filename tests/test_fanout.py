"""Loop Schema gate (schema_needs_approval) and depends_on fan-out. Temp DB only."""
from conftest import DASH, WORKER
from test_cloud_routing import env, get, provider, step  # noqa: F401 (env is a fixture)
from test_swarm_loop import FakeRunner, work

ROLES = ["developer", "tester", "contrarian"]
PASS = FakeRunner("ok\nVERDICT: PASS")


def node(client):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.patch("/nodes/pc/roles", json={"roles": ROLES}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)


def new_run(client, **extra):
    body = {"topic": "Ship a feature", "preferred_backend": "ollama", "auto_fan_out": False, **extra}
    return client.post("/runs", json=body, headers=DASH).json()["run_id"]


def schema(run_id, approval=True, **loops):
    subs = loops.get("sub_loops") or [
        {"sub_loop_id": "api", "goal": "Add the endpoint"},
        {"sub_loop_id": "docs", "goal": "Document it", "depends_on": ["api"]}]
    return {"run_id": run_id, "requires_approval": approval, "sub_loops": subs}


def submit(client, run_id, body=None):
    return client.post(f"/runs/{run_id}/loop-schema", json=body or schema(run_id), headers=DASH)


def tasks(client, run_id):
    return get(client, f"/runs/{run_id}")["tasks"]


def claim(client):
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()["task"]


def items(client, run_id, status="open"):
    return get(client, f"/action-items?run_id={run_id}&status={status}")


def done_order(client, run_id):
    return {(t["payload"]["sub_loop_id"], t["role"]) for t in tasks(client, run_id)
            if t["status"] == "done"}


def test_gated_schema_pauses_with_no_tasks_and_one_open_item(env):
    _, client, _ = env
    node(client)
    run_id = new_run(client)
    response = submit(client, run_id)
    assert (response.status_code, response.json()["status"]) == (201, "pending")
    assert tasks(client, run_id) == [] and claim(client) is None
    (item,) = items(client, run_id)
    assert (item["trigger"], item["ref"]) == ("schema_needs_approval", run_id)
    assert get(client, f"/runs/{run_id}/loop-schema")["status"] == "pending"
    assert get(client, f"/runs/{run_id}")["stage"] != "BLOCKED"


def test_dismissing_the_item_does_not_approve_it(env):
    _, client, _ = env
    node(client)
    run_id = new_run(client)
    submit(client, run_id)
    (item,) = items(client, run_id)
    resolved = client.post(f"/action-items/{item['action_id']}/resolve", headers=DASH)
    assert resolved.status_code == 409 and "approve" in resolved.json()["detail"]
    assert len(items(client, run_id)) == 1 and tasks(client, run_id) == []


def test_approval_fans_out_and_depends_on_orders_the_whole_chain(env, tmp_path):
    app, client, _ = env
    node(client)
    run_id = new_run(client)
    submit(client, run_id)
    approved = client.post(f"/runs/{run_id}/loop-schema/approve", headers=DASH)
    assert approved.json()["status"] == "approved"
    assert items(client, run_id) == [] and len(items(client, run_id, "resolved")) == 1
    created = tasks(client, run_id)
    assert [(t["payload"]["sub_loop_id"], t["role"]) for t in created] == [
        ("api", "developer"), ("docs", "developer")]
    assert created[1]["payload"]["depends_on"] == ["api"]
    assert "loop_schema" not in str(created[0]["payload"])
    order = []
    for _ in range(6):
        work(app, tmp_path, runner=PASS)
        now = done_order(client, run_id)
        order.append(next(iter(now - set(order))))
    # docs would be claimable after api's developer (it is older than api's reviewers).
    assert order == [("api", "developer"), ("api", "tester"), ("api", "contrarian"),
                     ("docs", "developer"), ("docs", "tester"), ("docs", "contrarian")]
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_a_dependent_is_not_claimable_while_its_dependency_is_unfinished(env, tmp_path):
    app, client, _ = env
    node(client)
    run_id = new_run(client)
    submit(client, run_id)
    client.post(f"/runs/{run_id}/loop-schema/approve", headers=DASH)
    work(app, tmp_path, runner=PASS)  # api developer
    nxt = claim(client)               # api tester, not the older docs developer
    assert (nxt["payload"]["sub_loop_id"], nxt["role"]) == ("api", "tester")
    assert claim(client) is None      # Nothing else may run yet.


def test_cloud_runner_honors_depends_on_too(env):
    app, client, cloud = env
    pid = provider(client)
    run_id = client.post("/runs", json={"topic": "Ship", "provider_id": pid,
                         "auto_fan_out": False}, headers=DASH).json()["run_id"]
    body = schema(run_id, approval=False, sub_loops=[
        {"sub_loop_id": "api", "goal": "Add it", "roles": ["developer", "tester"]},
        {"sub_loop_id": "docs", "goal": "Document it", "roles": ["developer"],
         "depends_on": ["api"]}])
    assert submit(client, run_id, body).json()["status"] == "approved"
    cloud.script = ["code", "ok\nVERDICT: PASS", "docs text"]
    assert [step(app) for _ in range(3)] == [True, True, True]
    assert "Sub-loop api" in cloud.prompt(0)
    assert "Act as a tester" in cloud.prompt(1)  # Before docs, though docs is older.
    assert "Sub-loop docs" in cloud.prompt(2)
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_roles_select_the_reviewers(env, tmp_path):
    app, client, _ = env
    node(client)
    run_id = new_run(client)
    body = schema(run_id, approval=False, sub_loops=[
        {"sub_loop_id": "solo", "goal": "Just do it", "roles": ["developer"]}])
    submit(client, run_id, body)
    work(app, tmp_path, runner=PASS)
    run = get(client, f"/runs/{run_id}")
    assert (run["status"], len(run["tasks"])) == ("completed", 1)
    other = new_run(client)
    body = schema(other, approval=False, sub_loops=[
        {"sub_loop_id": "skip", "goal": "No tester", "roles": ["developer", "contrarian"]}])
    submit(client, other, body)
    work(app, tmp_path, runner=PASS)
    follow = tasks(client, other)
    assert [t["role"] for t in follow] == ["developer", "contrarian"]
    assert follow[1]["payload"]["sub_loop_id"] == "skip"
    assert follow[1]["parent_task_id"] == follow[0]["task_id"]


def event_types(app):
    with app.state.db.transaction() as conn:
        return [r[0] for r in conn.execute("SELECT type FROM events")]


def test_rejection_creates_nothing_and_allows_a_revised_schema(env):
    app, client, _ = env
    node(client)
    run_id = new_run(client)
    submit(client, run_id)
    rejected = client.post(f"/runs/{run_id}/loop-schema/reject", json={"note": "too big"},
                           headers=DASH)
    assert rejected.json()["status"] == "rejected"
    assert items(client, run_id) == [] and tasks(client, run_id) == []
    assert get(client, f"/runs/{run_id}")["stage"] != "BLOCKED"
    assert client.post(f"/runs/{run_id}/loop-schema/approve", headers=DASH).status_code == 409
    assert submit(client, run_id).json()["status"] == "pending"  # Revised and resubmitted.
    assert "loop_schema.rejected" in event_types(app)


def test_submit_conflicts_and_validation(env):
    _, client, _ = env
    node(client)
    run_id = new_run(client)
    assert submit(client, run_id, schema("deadbeef0000")).status_code == 409  # Wrong run.
    assert submit(client, "nosuchrun0000", schema("nosuchrun0000")).status_code == 404
    cycle = schema(run_id, sub_loops=[{"sub_loop_id": "a", "goal": "g", "depends_on": ["b"]},
                                      {"sub_loop_id": "b", "goal": "g", "depends_on": ["a"]}])
    assert submit(client, run_id, cycle).status_code == 422
    assert submit(client, run_id).status_code == 201
    assert submit(client, run_id).status_code == 409  # Already pending.
    seeded = client.post("/runs", json={"topic": "x", "preferred_backend": "ollama"},
                         headers=DASH).json()["run_id"]
    assert submit(client, seeded, schema(seeded)).status_code == 409  # Has a developer task.
    reserved = client.post("/runs", json={"topic": "x", "spec": {"loop_schema": {}}}, headers=DASH)
    assert reserved.status_code == 422


def test_blocked_dependency_halts_everything_until_unblock(env, tmp_path):
    app, client, _ = env
    node(client)
    run_id = new_run(client, max_retries=0)
    submit(client, run_id)
    client.post(f"/runs/{run_id}/loop-schema/approve", headers=DASH)
    work(app, tmp_path, runner=FakeRunner("v1"))
    work(app, tmp_path, runner=FakeRunner("Broken.\nVERDICT: FAIL"))
    run = get(client, f"/runs/{run_id}")
    assert (run["stage"], run["status"]) == ("BLOCKED", "needs_review")
    assert claim(client) is None
    # unblock still needs a JSON body, even an empty one.
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    assert client.post(f"/runs/{run_id}/unblock", json={"add_retries": 1},
                       headers=DASH).status_code == 200
    again = claim(client)
    assert (again["payload"]["sub_loop_id"], again["role"]) == ("api", "developer")


def test_fan_out_uses_the_runs_provider_and_never_the_legacy_row(env):
    _, client, _ = env
    legacy = provider(client, kind="openrouter", label="legacy", default_model="a/legacy-model")
    chosen = provider(client, kind="openrouter", label="current", default_model="a/current-model")
    run_id = client.post("/runs", json={"topic": "Ship", "provider_id": chosen,
                         "auto_fan_out": False}, headers=DASH).json()["run_id"]
    submit(client, run_id, schema(run_id, approval=False))
    got = tasks(client, run_id)
    assert len(got) == 2 and {t["provider_id"] for t in got} == {chosen}
    assert legacy not in {t["provider_id"] for t in got}
