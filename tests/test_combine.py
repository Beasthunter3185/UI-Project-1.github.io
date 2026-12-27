"""Parts of a repo plan are merged, checked and reviewed as one, with real git and the real worker."""
import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, Runner, block, detail, enable, gates, make_repo, register, repo_run, sh, work, worktree_leftovers

from publisher import bare

PASS = "Fine.\nVERDICT: PASS"


@pytest.fixture
def repo(tmp_path):
    path = make_repo(tmp_path / "repos")  # Its own test must pass, or no part could finish alone.
    (path / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    sh(path, "commit", "-qam", "healthy")
    return path


def part(name, files, deps=(), roles=("developer",)):
    return {"sub_loop_id": name, "goal": f"do {name}", "roles": list(roles), "depends_on": list(deps),
            **({"brief": {"files": files}} if files else {})}


def plan(client, *parts, **extra):
    enable(client, roles=("developer", "tester", "contrarian"))
    client.post("/nodes/register", headers=WORKER, json={
        "node_id": "pc", "roles": ["developer", "tester", "contrarian"], "hardware": {"repo_merge": True}})
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    run_id = repo_run(client, register(client, url="https://github.com/o/demo"), auto_fan_out=False, **extra)
    reply = client.post(f"/runs/{run_id}/loop-schema", headers=DASH,
                        json={"run_id": run_id, "requires_approval": False, "sub_loops": list(parts)})
    assert reply.is_success, reply.text
    return run_id


def last(client, run_id):
    return next(t for t in detail(client, run_id)["tasks"]
                if t["payload"].get("sub_loop_id") == "combined" and t["role"] == "developer")


def show(repo, ref, path):
    return sh(repo, "show", f"{ref}:{path}")


def test_clean_parts_are_merged_without_a_model_and_read_once(client, app, tmp_path, repo):
    run_id = plan(client, part("api", ["calc.py"], roles=("developer", "contrarian")), part("docs", ["docs.md"]))
    for answer in (GOOD, PASS, block("docs.md", "Docs.\n")):
        assert detail(client, run_id)["status"] != "completed"
        work(app, tmp_path, Runner(answer))
    work(app, tmp_path, Runner())  # Nothing to answer: git did it.
    done = last(client, run_id)
    assert done["status"] == "done" and done["base_sha"] == sh(repo, "rev-parse", "main")
    branch = done["work_branch"]
    assert "a + b" in show(repo, branch, "calc.py") and show(repo, branch, "docs.md") == "Docs."
    reader = Runner(PASS)
    work(app, tmp_path, reader)
    assert "whether the parts fit together" in reader.prompts[0] and "Docs." in reader.prompts[0]
    assert detail(client, run_id)["status"] == "completed"
    assert not worktree_leftovers(tmp_path)
    # Only the whole is offered for publishing, and every commit in it is the agents' own.
    ready = client.get("/publish", headers=DASH).json()["ready"]
    assert [r["task_id"] for r in ready] == [done["task_id"]]
    refused = client.post("/publish", json={"task_id": detail(client, run_id)["tasks"][0]["task_id"]}, headers=DASH)
    assert refused.status_code == 409
    assert set(sh(repo, "log", "--format=%ce", f"main..{branch}").split()) == {bare.AGENT_EMAIL}


def test_a_failing_check_on_the_whole_is_repaired_by_the_model(client, app, tmp_path, repo):
    """Each part passes alone; together one's test meets the other's code."""
    run_id = plan(client, part("fix", ["calc.py"]), part("more", ["more.py", "tests/test_more.py"]), max_retries=3)
    work(app, tmp_path, Runner(block("calc.py", "def add(a, b):\n    return a + b\n\n\nsub = min\n")))
    work(app, tmp_path, Runner(block("more.py", "GAP = 1\n") + block(
        "tests/test_more.py", "import calc\nimport more\n\n\ndef test_more():\n"
        "    assert more.GAP == (0 if hasattr(calc, 'sub') else 1)\n")))
    work(app, tmp_path, Runner())
    task = last(client, run_id)
    assert task["status"] == "queued" and "Automatic checks did not pass" in task["payload"]["critique"]
    cheat = Runner(block("tests/test_more.py", "def test_more():\n    pass\n"))
    work(app, tmp_path, cheat)  # The parts' tests are existing tests by now.
    assert "test_more" in cheat.prompts[0] and "existing test" in last(client, run_id)["payload"]["critique"]
    work(app, tmp_path, Runner(block("more.py", "GAP = 0\n")))
    task = last(client, run_id)
    assert task["status"] == "done" and task["failures"] == 2
    assert show(repo, task["work_branch"], "more.py") == "GAP = 0"


def both(first):
    return block("calc.py", f"{first}\n\n\ndef add(a, b):\n    return a + b\n")


def test_a_conflict_is_shown_with_its_markers_and_resolved(client, app, tmp_path, repo):
    run_id = plan(client, part("one", None), part("two", None), max_retries=2)  # No file lists: both may touch calc.py.
    for answer in (both("ONE = 1"), both("TWO = 2")):
        work(app, tmp_path, Runner(answer))
    lazy = Runner(block("calc.py", "<<<<<<< HEAD\nONE = 1\n=======\nTWO = 2\n>>>>>>> x\n"))
    work(app, tmp_path, lazy)
    assert "Git could not merge the part two" in lazy.prompts[0] and "<<<<<<< HEAD" in lazy.prompts[0]
    assert "conflict markers" in last(client, run_id)["payload"]["critique"]
    work(app, tmp_path, Runner(both("ONE = 1\nTWO = 2")))
    task = last(client, run_id)
    assert task["status"] == "done" and "ONE = 1\nTWO = 2" in show(repo, task["work_branch"], "calc.py")
    for name in ("one", "two"):  # Both parts are really in it.
        sh(repo, "merge-base", "--is-ancestor", f"ckpt/{run_id}/{name}-a1", task["work_branch"])


def test_a_part_may_follow_two_others(client, app, tmp_path, repo):
    run_id = plan(client, part("a", ["calc.py"]), part("b", None, ["a"]), part("c", None, ["a"]),
                  part("d", ["d.md"], ["b", "c"]))
    for answer in (GOOD, block("b.md", "b\n"), block("c.md", "c\n")):
        work(app, tmp_path, Runner(answer))
    sh(repo, "commit", "-q", "--allow-empty", "-m", "moved on")  # The start must not follow main.
    before = Runner("no blocks", "no blocks")
    work(app, tmp_path, before)
    assert "b.md" in before.prompts[0] and "c.md" in before.prompts[0]
    d = next(t for t in detail(client, run_id)["tasks"] if t["payload"]["sub_loop_id"] == "d")
    assert d["base_sha"] and d["status"] == "queued"
    work(app, tmp_path, Runner(block("d.md", "d\n")))
    again = next(t for t in detail(client, run_id)["tasks"] if t["payload"]["sub_loop_id"] == "d")
    assert again["status"] == "done" and again["base_sha"] == d["base_sha"]
    assert sh(repo, "diff", "--name-only", d["base_sha"], again["work_branch"]).split() == ["d.md", "docs/agent-notes/d.md"]
    work(app, tmp_path, Runner())
    assert detail(client, run_id)["status"] == "completed"


def test_a_part_that_cannot_start_stops_the_run_and_says_why(client, app, tmp_path, repo):
    run_id = plan(client, part("one", None), part("two", None), part("three", None, ["one", "two"]))
    for answer in (both("ONE = 1"), both("TWO = 2")):
        work(app, tmp_path, Runner(answer))
    work(app, tmp_path, Runner())
    assert detail(client, run_id)["stage"] == "BLOCKED"
    item, = [i for i in client.get("/action-items", headers=DASH).json() if i["run_id"] == run_id]
    assert "part two does not merge" in item["detail"] and "calc.py" in item["detail"]


def test_an_older_worker_is_not_given_a_merge(client, app, tmp_path, repo):
    run_id = plan(client, part("api", ["calc.py"]), part("docs", ["docs.md"]))
    for answer in (GOOD, block("docs.md", "Docs.\n")):
        work(app, tmp_path, Runner(answer))
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE nodes SET hardware = '{}'")
    assert work(app, tmp_path, Runner()).task is None
    assert last(client, run_id)["status"] == "queued"


def test_one_part_or_no_repo_needs_no_combination(client, repo):
    run_id = plan(client, part("api", ["calc.py"]))
    assert len(detail(client, run_id)["tasks"]) == 1
    plain = client.post("/runs", json={"topic": "r", "auto_fan_out": False}, headers=DASH).json()["run_id"]
    subs = [part("a", None), part("b", None)]
    held = client.post(f"/runs/{plain}/loop-schema", headers=DASH, json={"run_id": plain, "sub_loops": subs})
    assert held.is_success and client.get(f"/runs/{plain}/loop-schema", headers=DASH).json()["combine"] == ""
