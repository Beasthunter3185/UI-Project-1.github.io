"""developer -> tester -> contrarian chaining, rework and per-role cloud routing."""
from conftest import DASH, WORKER
from test_cloud_routing import env, get, provider, step  # noqa: F401 (env is a fixture)
from test_swarm_loop import FakeRunner, work

ROLES = ["developer", "tester", "contrarian"]


def start(client, **extra):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.patch("/nodes/pc/roles", json={"roles": ROLES}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    body = {"topic": "Write fizzbuzz", "preferred_backend": "ollama", **extra}
    return client.post("/runs", json=body, headers=DASH).json()["run_id"]


def tasks(client, run_id):
    return get(client, f"/runs/{run_id}")["tasks"]


def by_role(client, run_id, role):
    return [t for t in tasks(client, run_id) if t["role"] == role]


def test_chain_runs_developer_tester_contrarian(env, tmp_path):
    app, client, _ = env
    run_id = start(client)
    assert [t["role"] for t in tasks(client, run_id)] == ["developer"]
    work(app, tmp_path, runner=FakeRunner("def fizzbuzz(): ..."))
    (tester,) = by_role(client, run_id, "tester")
    developer = by_role(client, run_id, "developer")[0]
    assert (tester["parent_task_id"], tester["status"]) == (developer["task_id"], "queued")
    assert tester["payload"]["review"] is True
    # A pointer, not the output itself.
    assert tester["payload"]["reviews"] == {"task_id": developer["task_id"],
                                            "artifact": f"{developer['task_id']}.json"}
    assert "fizzbuzz()" not in str(tester["payload"])
    assert by_role(client, run_id, "contrarian") == []
    assert get(client, f"/runs/{run_id}")["status"] != "completed"
    work(app, tmp_path, runner=FakeRunner("Tests pass.\nVERDICT: PASS"))
    (contrarian,) = by_role(client, run_id, "contrarian")
    assert contrarian["parent_task_id"] == developer["task_id"]
    assert get(client, f"/runs/{run_id}")["status"] != "completed"
    work(app, tmp_path, runner=FakeRunner("Holds up.\nVERDICT: PASS"))
    run = get(client, f"/runs/{run_id}")
    assert (run["status"], run["stage"]) == ("completed", "REACH")
    assert len(run["tasks"]) == 3 and all(t["status"] == "done" for t in run["tasks"])


def test_rejection_reworks_developer_then_reruns_the_chain(env, tmp_path):
    app, client, _ = env
    run_id = start(client)
    work(app, tmp_path, runner=FakeRunner("v1"))
    work(app, tmp_path, runner=FakeRunner("No tests.\nVERDICT: FAIL"))
    developer = by_role(client, run_id, "developer")[0]
    assert developer["status"] == "queued"
    assert "No tests." in developer["payload"]["critique"]
    assert get(client, f"/runs/{run_id}")["status"] != "completed"
    work(app, tmp_path, runner=FakeRunner("v2"))
    assert by_role(client, run_id, "developer")[0]["attempt"] == 2
    work(app, tmp_path, runner=FakeRunner("OK.\nVERDICT: PASS"))
    # A contrarian rejection also goes back to the developer, and the tester runs again.
    work(app, tmp_path, runner=FakeRunner("Too fragile.\nVERDICT: FAIL"))
    assert by_role(client, run_id, "developer")[0]["status"] == "queued"
    assert "Too fragile." in by_role(client, run_id, "developer")[0]["payload"]["critique"]
    work(app, tmp_path, runner=FakeRunner("v3"))
    assert [t["status"] for t in by_role(client, run_id, "contrarian")] == ["queued"]
    work(app, tmp_path, runner=FakeRunner("OK.\nVERDICT: PASS"))  # The tester, not the contrarian.
    assert by_role(client, run_id, "tester")[0]["attempt"] == 3
    work(app, tmp_path, runner=FakeRunner("Fine now.\nVERDICT: PASS"))
    run = get(client, f"/runs/{run_id}")
    assert (run["status"], len(run["tasks"])) == ("completed", 3)


def test_rejection_blocks_the_run_when_retries_are_used_up(env, tmp_path):
    app, client, _ = env
    run_id = start(client, max_retries=0)
    work(app, tmp_path, runner=FakeRunner("v1"))
    work(app, tmp_path, runner=FakeRunner("Broken.\nVERDICT: FAIL"))
    run = get(client, f"/runs/{run_id}")
    assert (run["stage"], run["status"]) == ("BLOCKED", "needs_review")
    assert {t["role"]: t["status"] for t in run["tasks"]}["developer"] == "failed"


def test_single_task_mode_completes_without_reviews(env, tmp_path):
    app, client, _ = env
    run_id = start(client, chain_reviews=False)
    work(app, tmp_path, runner=FakeRunner("done"))
    run = get(client, f"/runs/{run_id}")
    assert (run["status"], len(run["tasks"])) == ("completed", 1)
    assert "orchestration" not in run["spec"]


def test_role_routing_sends_a_reviewer_to_the_cloud(env, tmp_path):
    app, client, cloud = env
    pid = provider(client)
    run_id = start(client, role_routing={"tester": {"provider_id": pid, "model": "llama-3.3-70b"}})
    work(app, tmp_path, runner=FakeRunner("code"))
    (tester,) = by_role(client, run_id, "tester")
    assert (tester["provider_id"], tester["model"]) == (pid, "llama-3.3-70b")
    # The worker is not offered it; the coordinator's cloud runner takes it.
    assert client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()["task"] is None
    cloud.script = ["Good.\nVERDICT: PASS"]
    assert step(app) is True
    assert "Work to review:\ncode" in cloud.prompt(0)
    assert by_role(client, run_id, "tester")[0]["claimed_by"] == "coordinator-cloud"
    (contrarian,) = by_role(client, run_id, "contrarian")
    assert contrarian["provider_id"] is None  # No route given: local.
    work(app, tmp_path, runner=FakeRunner("Fine.\nVERDICT: PASS"))
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_bad_role_routing_is_rejected_at_creation(env):
    app, client, _ = env
    body = {"topic": "t", "role_routing": {"tester": {"provider_id": "nope"}}}
    assert client.post("/runs", json=body, headers=DASH).status_code == 422
    assert client.get("/runs", headers=DASH).json() == []


def test_loop_outputs_are_kept_per_attempt_for_the_timeline(env, tmp_path):
    app, client, _ = env
    run_id = start(client)
    work(app, tmp_path, runner=FakeRunner("draft one"))
    work(app, tmp_path, runner=FakeRunner("Needs work.\nVERDICT: FAIL"))
    work(app, tmp_path, runner=FakeRunner("draft two"))
    run = get(client, f"/runs/{run_id}")
    developer = by_role(client, run_id, "developer")[0]

    def text(artifact):
        data = client.get(f"/runs/{run_id}/artifacts/{artifact['artifact_id']}/download",
                          headers=DASH)
        return data.json()["response"]

    mine = [a for a in run["artifacts"] if a["task_id"] == developer["task_id"]]
    current = [a for a in mine if a["kind"] == "output"]
    prior = [a for a in mine if a["kind"] == "history"]
    assert [text(a) for a in current] == ["draft two"]
    assert [text(a) for a in prior] == ["draft one"]  # Not lost to the overwrite.
    assert prior[0]["created_at"] < current[0]["created_at"]
    # The reviewer's rejection is kept on the tester output and as the developer's critique.
    tester = by_role(client, run_id, "tester")[0]
    assert "Needs work." in developer["payload"]["critique"]
    assert any("VERDICT: FAIL" in text(a) for a in run["artifacts"]
               if a["task_id"] == tester["task_id"])
    # One rework, so exactly one earlier version is kept.
    assert len([a for a in run["artifacts"] if a["kind"] == "history"]) == 1
