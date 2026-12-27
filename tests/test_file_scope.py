"""Hard file scope on repo tasks: the worker refuses first, the coordinator checks again."""
import pytest
from conftest import DASH, WORKER
from repo_helpers import (GOOD, Runner, block, detail, enable, gates, make_repo, register, repo_run, sh, work,
                          worktree_leftovers)
from test_worker_repo_tools import assignment

from coordinator import file_scope
from coordinator.models import Task
from worker_node.repo_task import NotVerified, RepoTask
from worker_node.schemas import TaskPayload


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repos")


def scoped(client, files=("calc.py",), **extra):
    """A repo run whose one task may change only `files`."""
    run_id = repo_run(client, register(client), auto_fan_out=False, **extra)
    body = {"topic": "Fix add", "run_id": run_id, "role": "developer", "payload": {"prompt": "Fix add"},
            "allowed_files": list(files)}
    reply = client.post("/tasks", json=body, headers=DASH)
    assert reply.status_code == 201, reply.text
    return run_id


def verdicts(client, app, run_id):
    with app.state.db.transaction() as conn:
        return [r[0] for r in conn.execute("SELECT json_extract(data, '$.reason') FROM events "
                                           "WHERE type = 'task.verdict' ORDER BY id")]


def test_problem():
    assert file_scope.problem(["a", "b"], None) is None and file_scope.problem(None, None) is None
    assert file_scope.problem(["a"], ["a", "b"]) is None and file_scope.problem([], ["a"]) is None
    assert "A.py" in file_scope.problem(["A.py"], ["a.py"])  # Case matters.
    assert "update the worker" in file_scope.problem(None, ["a"])
    assert "and 5 more" in file_scope.problem([f"f{i}" for i in range(15)], ["a"])


@pytest.mark.parametrize("extra", [block("other.py", "x = 1\n"), block("tests/test_new.py", "x = 1\n")])
def test_an_out_of_scope_edit_costs_a_round_and_changes_nothing(client, app, tmp_path, repo, extra):
    enable(client)
    run_id = scoped(client)
    runner = Runner(GOOD + extra, GOOD)
    work(app, tmp_path, runner)
    task = detail(client, run_id)["tasks"][0]
    assert (task["status"], task["attempt"], task["allowed_files"]) == ("queued", 1, ["calc.py"])
    assert gates(client, run_id) == [] and worktree_leftovers(tmp_path) == []
    # Not even the allowed half of the answer was committed.
    assert sh(repo, "rev-parse", f"wip/{run_id}/main") == sh(repo, "rev-parse", "main")
    name = extra.split()[2]
    assert "file scope" in verdicts(client, app, run_id)[0] and name in verdicts(client, app, run_id)[0]

    work(app, tmp_path, runner)
    assert name in runner.prompts[1] and "only these files" in runner.prompts[0]
    assert "return a - b" in runner.prompts[0]  # Allowed files are shown though the task names none.
    task = detail(client, run_id)["tasks"][0]
    assert (task["status"], task["attempt"]) == ("done", 2)
    assert sh(repo, "diff", "--name-only", "main", f"ckpt/{run_id}/main-a2") == "calc.py"
    with app.state.db.transaction() as conn:
        assert conn.execute("SELECT failures FROM tasks").fetchone()[0] == 1


def test_repeated_violations_block_the_run_and_unblock_still_takes_an_empty_body(client, app, tmp_path, repo):
    enable(client)
    run_id = scoped(client, max_rounds=2)
    bad = "=== DELETE: tests/test_calc.py ===\n"
    work(app, tmp_path, Runner(bad))
    work(app, tmp_path, Runner(bad))
    assert detail(client, run_id)["stage"] == "BLOCKED"
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).is_success
    work(app, tmp_path, Runner(GOOD))
    assert detail(client, run_id)["tasks"][0]["status"] == "done"


def test_the_staged_diff_is_checked_whatever_the_answer_said(tmp_path, repo):
    task = Task(task_id="t", topic="t", created_at=0, run_id="abcdef123456", attempt=1)

    def prepared():
        found = RepoTask(tmp_path / "repos", task, assignment(allowed_files=["calc.py"]),
                         TaskPayload(prompt="p"))
        found.tree.create()
        found._context()
        return found

    found = prepared()
    try:
        (found.tree.path / "stray.py").write_text("x")
        with pytest.raises(NotVerified, match="stray.py"):
            found._write(GOOD)
        assert found.tree.head() == found.tree.base_sha
    finally:
        found.tree.close()
    found = prepared()
    try:  # A rename counts as both paths.
        (found.tree.path / "calc.py").rename(found.tree.path / "moved.py")
        assert found.tree.staged() == ["calc.py", "moved.py"]
    finally:
        found.tree.close()


@pytest.mark.parametrize("changed, words", [
    ({}, "update the worker"), ({"changed_files": ["calc.py", "x.py"]}, "x.py")])
def test_the_coordinator_refuses_passing_checks_without_a_clean_scope(client, app, repo, changed, words):
    enable(client)
    run_id = scoped(client)
    claim = client.post("/tasks/claim", json={"node_id": "pc", "repos": ["demo"]}, headers=WORKER).json()
    assert claim["repo"]["allowed_files"] == ["calc.py"] and "allowed_files" not in claim["task"]["payload"]
    path, proof = f"/tasks/{claim['task']['task_id']}", {"node_id": "pc", "lease_id": claim["lease"]["lease_id"]}

    def send(what, body):
        return client.post(f"{path}/{what}", json={**proof, **body}, headers=WORKER)

    send("advance", {"to_stage": "ISOLATE"})
    report = {"run_id": run_id, "sub_loop_id": "main", "attempt": 1, "branch": f"wip/{run_id}/main",
              "base_sha": "a" * 40}
    assert send("progress", {"report": report}).is_success
    send("advance", {"to_stage": "RUN"}), send("advance", {"to_stage": "GOVERN"})
    results = [{"name": "pytest", "status": "passed", "exit_code": 0, "duration_seconds": 1}]
    reply = send("gate", {"head_sha": "b" * 40, "results": results, **changed})
    assert reply.json() == {"passed": False, "attempt": 1}
    assert send("advance", {"to_stage": "TRACE"}).status_code == 409
    task = detail(client, run_id)["tasks"][0]
    assert task["status"] == "queued" and words in task["payload"]["critique"]
    assert gates(client, run_id) == []


def test_a_part_with_files_is_scoped_only_in_a_repo_run(client, app, tmp_path, repo):
    def fan_out(run_id):
        subs = [{"sub_loop_id": "api", "goal": "g", "brief": {"files": ["calc.py"]}},
                {"sub_loop_id": "free", "goal": "g"}]
        reply = client.post(f"/runs/{run_id}/loop-schema", headers=DASH,
                            json={"run_id": run_id, "requires_approval": False, "sub_loops": subs})
        assert reply.is_success, reply.text
        return [t["allowed_files"] for t in detail(client, run_id)["tasks"]]

    assert fan_out(repo_run(client, register(client), auto_fan_out=False)) == [["calc.py"], None, None]
    plain = client.post("/runs", json={"topic": "r", "auto_fan_out": False}, headers=DASH).json()["run_id"]
    assert fan_out(plain) == [None, None]


def test_a_second_attempt_is_not_refused_for_the_workers_own_note(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client), auto_fan_out=False)
    subs = [{"sub_loop_id": "api", "goal": "fix calc.py", "roles": ["developer"], "brief": {"files": ["calc.py"]}}]
    assert client.post(f"/runs/{run_id}/loop-schema", headers=DASH, json={
        "run_id": run_id, "requires_approval": False, "sub_loops": subs}).is_success
    work(app, tmp_path, Runner(block("calc.py", "def add(a, b):\n    return a * b\n")))
    work(app, tmp_path, Runner(GOOD))
    assert detail(client, run_id)["tasks"][0]["status"] == "done"


def test_allowed_files_needs_a_repo_task_and_safe_paths(client, repo):
    plain = client.post("/runs", json={"topic": "r", "auto_fan_out": False}, headers=DASH).json()["run_id"]
    bound = repo_run(client, register(client), auto_fan_out=False)

    def send(run_id, files, **payload):
        body = {"topic": "t", "run_id": run_id, "payload": {"prompt": "p", **payload}, "allowed_files": files}
        return client.post("/tasks", json=body, headers=DASH).status_code

    assert send(plain, ["a.py"]) == send(None, ["a.py"]) == send(bound, ["a.py"], review=True) == 422
    for bad in ([], ["../a"], ["/a"], ["C:/a"], ["a\\b"], [".git/config"]):
        assert send(bound, bad) == 422, bad
    assert send(bound, ["a.py"]) == 201
