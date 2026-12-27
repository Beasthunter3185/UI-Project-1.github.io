"""The real worker against the real coordinator: worktree, checks, gate, review, rework."""
import asyncio
import json

import pytest
from conftest import DASH, WORKER
from repo_helpers import (BAD, GOOD, PYTEST, Runner, block, detail, enable, gates, make_repo, register, repo_run,
                          sh, work, worktree_leftovers)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repos")


def test_fail_then_fix_then_reviewers_see_the_verified_diff(client, app, tmp_path, repo):
    enable(client, roles=("developer", "tester", "contrarian"))
    run_id = repo_run(client, register(client))
    first = sh(repo, "rev-parse", "main")
    runner = Runner(BAD, "Now it adds.\n" + GOOD, "Looks right.\nVERDICT: PASS", "Fine.\nVERDICT: PASS")

    work(app, tmp_path, runner)
    run = detail(client, run_id)
    assert [t["status"] for t in run["tasks"]] == ["queued"] and run["artifacts"] == []  # Nothing to review.
    assert "return a - b" in runner.prompts[0] and "tests/test_calc.py" in runner.prompts[0]
    sh(repo, "commit", "-q", "--allow-empty", "-m", "main moved on")

    work(app, tmp_path, runner)
    assert "assert 6 == 5" in runner.prompts[1] and "return a * b" in runner.prompts[1]  # Carries on.
    developer = detail(client, run_id)["tasks"][0]
    assert (developer["status"], developer["verdict"], developer["attempt"]) == ("done", "PASS", 2)
    assert developer["base_sha"] == first  # The base did not move with main.
    found = [(g["attempt"], g["check_name"], g["status"], g["exit_code"]) for g in gates(client, run_id)]
    assert found == [(1, "pytest", "failed", 1), (2, "pytest", "passed", 0)]
    snapshot = sh(repo, "rev-parse", f"ckpt/{run_id}/main-a2")
    assert snapshot == gates(client, run_id)[1]["head_sha"]
    assert "a + b" in sh(repo, "show", f"{snapshot}:calc.py")
    assert sh(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split() == [
        f"ckpt/{run_id}/main-a2", "main", f"wip/{run_id}/main"]

    work(app, tmp_path, runner)
    work(app, tmp_path, runner, allow=False)  # Reviewers need no repo access.
    for prompt in runner.prompts[2:]:
        assert "+    return a + b" in prompt and "pytest: passed" in prompt and "Now it adds" not in prompt
    run = detail(client, run_id)
    assert run["stage"] == "REACH" and [t["repo_id"] is None for t in run["tasks"]] == [False, True, True]
    # The operator's checkout was never touched, and nothing is left behind.
    assert sh(repo, "status", "--porcelain") == "" and "a - b" in (repo / "calc.py").read_text()
    assert worktree_leftovers(tmp_path) == [] and len(sh(repo, "worktree", "list").splitlines()) == 1
    assert "secret" not in json.dumps(run)


def test_a_reviewers_rejection_reworks_the_same_branch(client, app, tmp_path, repo):
    enable(client, roles=("developer", "tester", "contrarian"))
    run_id = repo_run(client, register(client))
    note = block("notes.md", "How add works.\n")
    runner = Runner(GOOD, "Add notes.\nVERDICT: FAIL", note, "ok\nVERDICT: PASS")
    for _ in range(4):
        work(app, tmp_path, runner)
    assert "Add notes" in runner.prompts[2]
    assert "+How add works." in runner.prompts[3] and "+    return a + b" in runner.prompts[3]
    assert [g["status"] for g in gates(client, run_id)] == ["passed", "passed"]
    assert sh(repo, "rev-parse", "--verify", f"ckpt/{run_id}/main-a2")


def test_refused_edits_cost_a_round_and_reach_the_next_prompt(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client), max_rounds=2)
    cheat = block("tests/test_calc.py", "def test_add():\n    pass\n")
    runner = Runner(cheat, "no blocks here")
    work(app, tmp_path, runner)
    work(app, tmp_path, runner)
    assert "existing test" in runner.prompts[1]
    run = detail(client, run_id)
    assert run["stage"] == "BLOCKED" and gates(client, run_id) == [] and worktree_leftovers(tmp_path) == []


def test_losing_the_lease_drops_uncommitted_work_and_the_worktree(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client))
    started = asyncio.Event()

    async def hang():
        started.set()
        await asyncio.sleep(60)

    async def toggle_off(jobs, job):
        await started.wait()
        tree = tmp_path / "repos" / ".agent-worktrees" / "demo" / run_id / "main"
        (tree / "half.py").write_text("half")
        jobs.cancel_all("compute disabled")

    work(app, tmp_path, Runner(hang), during=toggle_off)
    assert worktree_leftovers(tmp_path) == []
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    assert detail(client, run_id)["tasks"][0]["status"] == "queued"
    work(app, tmp_path, Runner(GOOD))
    task = detail(client, run_id)["tasks"][0]
    assert task["status"] == "done" and "half.py" not in sh(repo, "ls-tree", "-r", "--name-only", task["work_branch"])


def test_a_dependent_sub_loop_starts_from_the_verified_commit(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client), auto_fan_out=False)
    subs = [{"sub_loop_id": "api", "goal": "fix calc.py", "roles": ["developer"]},
            {"sub_loop_id": "docs", "goal": "document", "roles": ["developer"], "depends_on": ["api"]}]
    schema = {"run_id": run_id, "requires_approval": False, "sub_loops": subs}
    assert client.post(f"/runs/{run_id}/loop-schema", json=schema, headers=DASH).status_code in (200, 201)
    work(app, tmp_path, Runner(GOOD))
    work(app, tmp_path, Runner(block("docs.md", "Docs.\n")))
    api, docs, _ = detail(client, run_id)["tasks"]
    assert docs["status"] == "done" and docs["base_sha"] == sh(repo, "rev-parse", f"ckpt/{run_id}/api-a1")
    assert api["base_sha"] == sh(repo, "rev-parse", "main")


def test_a_worker_that_did_not_opt_in_is_never_given_repo_work(client, app, tmp_path, repo):
    enable(client)
    repo_run(client, register(client))
    assert work(app, tmp_path, Runner(GOOD), allow=False).task is None
    assert PYTEST and WORKER


def test_worker_settings_need_a_real_folder(tmp_path):
    from pydantic import ValidationError
    from worker_node.config import WorkerSettings
    base = {"coordinator_url": "http://t", "worker_auth_token": "x", "node_id": "pc"}
    assert WorkerSettings(**base).allow_checks is False and WorkerSettings(**base, allow_checks="1").allow_checks
    for bad in ("relative/folder", str(tmp_path / "missing")):
        with pytest.raises(ValidationError):
            WorkerSettings(**base, repos_root=bad)
