"""Freezing a schematic and handing it off: no task or worktree until the plan is approved."""
from conftest import DASH, WORKER
from test_cloud_routing import env, get  # noqa: F401 (env is a fixture)
from test_hierarchy import pc
from test_schematics import PLAN, call, counts, session

from worker_node.schemas import TaskPayload


def test_freeze_checks_questions_version_and_repo_dependencies(env):
    app, client, _ = env
    sid = session(client, {**PLAN, "open_questions": ["Which encoding?"]})
    path = f"/schematics/{sid}/freeze"
    call(client, "POST", path, {"version": 2}, 409)
    assert "still open" in call(client, "POST", path, {"version": 1}, 409)["detail"]
    frozen = call(client, "POST", path, {"version": 1, "accept_open_questions": True}, 200)
    api, docs = frozen["task_specs"]
    assert "app/export.py" in api["prompt"] and "Old URLs keep working" in api["prompt"]
    assert docs["depends_on"] == ["api"] and api["checks"] == ["pytest"]
    assert counts(app) == (0, 0, 0)
    call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 1, "draft": PLAN}, 409)
    call(client, "POST", f"/schematics/{sid}/messages", {"content": "x"}, 409)
    assert call(client, "POST", f"/schematics/{sid}/reopen", None, 200)["status"] == "open"
    repo = call(client, "POST", "/repos", {"name": "r", "root_path": "r"}, 201)["repo_id"]
    wide = [{"id": i, "goal": "g"} for i in "ab"] + [{"id": "c", "goal": "g", "depends_on": ["a", "b"]}]
    sid = session(client, {"parts": wide}, repo_id=repo)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)  # The PC merges a and b first.
    sid = session(client, {"parts": [{"id": "combined", "goal": "g"}]}, repo_id=repo)
    assert "rename" in call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 409)["detail"]


def frozen(client, plan=PLAN, **extra):
    sid = session(client, plan, **extra)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    return sid


def test_hand_off_creates_no_task_until_approved(env, tmp_path):
    app, client, _ = env
    pc(client)
    sid = frozen(client)
    done = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)
    run_id = done["run_id"]
    assert (done["status"], done["loop_schema_status"]) == ("handed_off", "pending")
    assert counts(app) == (1, 0, 0)
    claim = {"node_id": "pc"}
    assert client.post("/tasks/claim", json=claim, headers=WORKER).json()["task"] is None
    assert [i["trigger"] for i in get(client, "/action-items")] == ["schema_needs_approval"]
    call(client, "POST", f"/schematics/{sid}/hand-off", {}, 409)
    assert counts(app)[0] == 1 and len(list((tmp_path / "runs").glob("*/*"))) == 1
    call(client, "POST", f"/runs/{run_id}/loop-schema/approve", None, 200)
    task = client.post("/tasks/claim", json=claim, headers=WORKER).json()["task"]
    # Today's worker accepts the payload, and the brief is in the prompt it already reads.
    assert "app/export.py" in TaskPayload(**task["payload"]).prompt
    assert task["payload"]["goal"] == "Add the export"


def test_reviewers_get_the_brief(env, tmp_path):
    from test_swarm_loop import FakeRunner, work
    app, client, _ = env
    pc(client)
    run_id = call(client, "POST", f"/schematics/{frozen(client)}/hand-off", {}, 201)["run_id"]
    call(client, "POST", f"/runs/{run_id}/loop-schema/approve", None, 200)
    work(app, tmp_path, runner=FakeRunner("code"))
    tester = next(t for t in get(client, f"/runs/{run_id}")["tasks"] if t["role"] == "tester")
    assert "Old URLs keep working" in tester["payload"]["prompt"]


def test_a_rejected_plan_can_be_reopened(env):
    app, client, _ = env
    sid = frozen(client)
    run_id = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)["run_id"]
    call(client, "POST", f"/schematics/{sid}/reopen", None, 409)
    call(client, "POST", f"/runs/{run_id}/loop-schema/reject", {"note": "no"}, 200)
    call(client, "POST", f"/schematics/{sid}/reopen", None, 200)
    assert counts(app)[1:] == (0, 0)


def test_repo_hand_off_binds_the_checks_and_rounds(env):
    app, client, _ = env
    repo = call(client, "POST", "/repos", {"name": "r", "root_path": "r"}, 201)["repo_id"]
    call(client, "PATCH", "/config", {"default_max_rounds": 4, "allowed_checks": ["pytest", "ruff"],
                                      "default_checks": ["ruff"]}, 200)
    run_id = call(client, "POST", f"/schematics/{frozen(client, repo_id=repo)}/hand-off", {}, 201)["run_id"]
    run = get(client, f"/runs/{run_id}")
    assert (run["repo_id"], run["max_rounds"]) == (repo, 4)
    assert [c["name"] for c in run["stop_hook_policy"]["checks"]] == ["pytest"]
    call(client, "POST", f"/runs/{run_id}/loop-schema/approve", None, 200)
    first = get(client, f"/runs/{run_id}")["tasks"][0]
    assert first["worktree_path"] == f"r/{run_id}/api" and first["base_sha"] is None
    bare = {"parts": [{"id": "a", "goal": "g"}]}
    run_id = call(client, "POST", f"/schematics/{frozen(client, bare, repo_id=repo)}/hand-off", {}, 201)["run_id"]
    assert [c["name"] for c in get(client, f"/runs/{run_id}")["stop_hook_policy"]["checks"]] == ["ruff"]
    other = {"parts": [{"id": "a", "goal": "g", "checks": ["svg-build"]}]}
    sid = frozen(client, other, repo_id=repo)
    assert "not allowed" in call(client, "POST", f"/schematics/{sid}/hand-off", {}, 422)["detail"]
    assert get(client, f"/schematics/{sid}")["status"] == "frozen"


def test_a_repo_with_its_own_checks_uses_them(env):
    app, client, _ = env
    repo = call(client, "POST", "/repos", {"name": "r", "root_path": "r"}, 201)["repo_id"]
    offered = {"r": {"checks": ["lint", "test"], "apart": True}}
    client.post("/nodes/register", json={"node_id": "pc", "hardware": {"projects": offered}}, headers=WORKER)
    part = {"id": "a", "goal": "g"}

    def checks(*names, second=()):
        parts = [{**part, "checks": list(names)}, *([{"id": "b", "goal": "g", "depends_on": ["a"], "checks": list(second)}] if second else [])]
        sid = frozen(client, {"parts": parts}, repo_id=repo)
        reply = client.post(f"/schematics/{sid}/hand-off", json={}, headers=DASH)
        return reply.text if reply.status_code != 201 else [
            c["name"] for c in get(client, f"/runs/{reply.json()['run_id']}")["stop_hook_policy"]["checks"]]

    assert checks() == ["project:lint", "project:test"]  # Not the saved default, pytest: it would run strangers' code outside the box.
    assert checks("project:test", "ruff") == ["ruff", "project:test"]
    assert "separate Linux box" in checks("pytest") and "no PC offers project:gone" in checks("project:gone")
    assert "5 different checks" in checks("project:lint", "project:test", "ruff", second=["pytest", "node-check"])
