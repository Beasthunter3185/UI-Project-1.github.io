"""A bug is shown by a new test before it is fixed: real git, the real worker and real test runs."""
import sys
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from repo_helpers import PYTEST, Runner, block, detail, enable, gates, make_repo, register, repo_run, sh, work

from worker_node import project_suggest, test_output
from worker_node.projects import Place, Project

PY = Path(sys.executable).as_posix()
PASS = "Fine.\nVERDICT: PASS"
CODE = "def add(a, b):\n    return a + b\n\n\ndef total(xs):\n    return {}\n"
FIXED = block("calc.py", CODE.format("sum(xs)"))
SHOWS = block("tests/test_total.py", "from calc import total\n\n\ndef test_total_counts_every_item():\n    assert total([1, 2]) == 3\n")


def flaky(tmp_path, name="flake"):
    """Python that fails as many more times as the file says."""
    path = tmp_path / name
    path.write_text("0")
    return path, (f"\n\ndef test_sometimes():\n    import pathlib\n    left = pathlib.Path({path.as_posix()!r})\n    n = int(left.read_text())\n"
                  "    left.write_text(str(max(0, n - 1)))\n    assert n == 0\n")


@pytest.fixture
def repo(tmp_path):
    """total() forgets the first item. One other test fails already and has nothing to do with it."""
    path = make_repo(tmp_path / "repos")
    (path / "calc.py").write_text(CODE.format("sum(xs[1:])"))
    (path / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\ndef test_old():\n    assert False, 'known for years'\n")
    sh(path, "commit", "-qam", "a bug")
    return path


def part(name="total", files=("calc.py",), roles=("developer",), bug=True, deps=()):
    return {"sub_loop_id": name, "goal": "total() leaves out the first item", "roles": list(roles), "depends_on": list(deps),
            "fixes_bug": bug, **({"brief": {"files": list(files)}} if files else {})}


def plan(client, *parts, hardware=None, code=200, approve=True, **extra):
    enable(client, roles=("developer", "tester", "contrarian"))
    client.post("/nodes/register", headers=WORKER, json={"node_id": "pc", "roles": ["developer", "tester", "contrarian"],
                                                         "hardware": {"repo_merge": True, "bug_proof": True} if hardware is None else hardware})
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    run_id = repo_run(client, register(client, url="https://github.com/o/demo"), auto_fan_out=False, **{"max_retries": 8, **extra})
    reply = client.post(f"/runs/{run_id}/loop-schema", headers=DASH, json={"run_id": run_id, "requires_approval": not approve, "sub_loops": list(parts or [part()])})
    assert reply.is_success == (code == 200) and reply.status_code in (code, 201), reply.text
    return run_id if code == 200 else reply.json()["detail"]


def task(client, run_id, name, role="developer"):
    return next(t for t in detail(client, run_id)["tasks"] if t["payload"].get("sub_loop_id") == name and t["role"] == role)


def rows(client, run_id, name):
    found = task(client, run_id, name)
    return {g["check_name"]: g for g in gates(client, run_id) if (g["task_id"], g["attempt"]) == (found["task_id"], found["attempt"])}


def go(app, tmp_path, *answers, **settings):
    """One task per answer. Returns the last prompt."""
    for answer in answers:
        runner = Runner(answer)
        work(app, tmp_path, runner, **settings)
    return runner.prompts[0] if runner.prompts else ""


def test_the_bug_is_shown_then_judged_then_fixed(client, app, tmp_path, repo):
    run_id = plan(client, part(roles=("developer", "contrarian")))
    asked = go(app, tmp_path, SHOWS)
    assert "write only a new test" in asked and "leaves out the first item" in asked and "all Python tests of the repo" not in asked
    shown = rows(client, run_id, "total-proof")
    assert set(shown) == {"bug-shown"} and shown["bug-shown"]["status"] == "passed"
    assert "3 of 3 runs" in shown["bug-shown"]["output"] and "assert 2 == 3" in shown["bug-shown"]["output"]
    # Nobody fixes anything before the tester has said that this is the bug. A tester reads it although the part has none.
    assert task(client, run_id, "total")["status"] == "queued"
    judged = go(app, tmp_path, PASS)
    assert "is this the bug that was reported?" in judged and "assert 2 == 3" in judged and "test_total_counts_every_item" in judged
    assert "Take care" not in judged
    assert "The developer is not allowed" not in judged  # What holds for a fix would only confuse here.
    asked = go(app, tmp_path, FIXED)
    assert "You may not change it" in asked and "assert total([1, 2]) == 3" in asked and "assert 2 == 3" in asked
    proof, fix = task(client, run_id, "total-proof"), task(client, run_id, "total")
    assert fix["status"] == "done" and fix["failures"] == 0
    assert fix["base_sha"] == shown["bug-shown"]["head_sha"] and proof["base_sha"] == sh(repo, "rev-parse", "main")
    after = rows(client, run_id, "total")
    assert after["bug-fixed"]["status"] == "passed" and "3 of 3 runs" in after["bug-fixed"]["output"]
    # test_old failed before anyone touched the code.
    assert after["pytest"]["status"] == "failed" and after["pytest"]["known"] and after["pytest"]["required"]
    read = go(app, tmp_path, PASS)
    assert "only in tests that failed before this work: tests/test_calc.py::test_old" in read and "written before the fix" in read and "def test_total_counts" in read
    assert "failed on the old code and passes now" in read
    assert detail(client, run_id)["status"] == "completed"
    # The fix is offered with its test in it, and the test alone is not.
    ready, = client.get("/publish", headers=DASH).json()["ready"]
    assert ready["task_id"] == fix["task_id"] and "test_total_counts" in sh(repo, "show", f"{ready['head_sha']}:tests/test_total.py")
    assert "only the test" in client.post("/publish", json={"task_id": proof["task_id"]}, headers=DASH).json()["detail"]
    said = {s["title"]: "\n".join(s["lines"]) for s in client.get(f"/runs/{run_id}/report", headers=DASH).json()["sections"]}
    assert "tests/test_total.py (new" in said["What changed"] and "calc.py (+1 -1)" in said["What changed"]
    assert "has not passed since: pytest (tests/test_calc.py::test_old)" in said["Not tested"]
    assert "bug-shown passed" in said["Checks"] and "pytest failed only in tests that failed before this work" in said["Checks"]


def test_a_test_that_shows_nothing_is_sent_back(client, app, tmp_path, repo):
    left, body = flaky(tmp_path)
    run_id = plan(client)
    first = "tests/test_first.py"
    tries = [
        (FIXED, "is not a test file"),
        (block("tests/test_calc.py", "def test_x():\n    assert False\n"), "exists already"),
        ("=== DELETE: tests/test_calc.py ===", "nothing may be deleted"),
        (block("tests/helper.py", "X = 1\n"), "no test was found"),
        (block("tests/it's.py", "def test_x():\n    assert False\n"), "cannot be run alone"),
        (block(first, "from calc import total\n\n\ndef test_ok():\n    assert total([0, 3]) == 3\n"), "does not show the bug"),
        (block(first, "from calc import summe\n\n\ndef test_ok():\n    assert summe([1]) == 1\n"), "could not be run as a test"),
        (block(first, body.strip() + "\n"), "failed in 1 of 3 runs"),
    ]
    for n, (answer, why) in enumerate(tries, 1):
        left.write_text("1")
        go(app, tmp_path, answer)
        proof = task(client, run_id, "total-proof")
        assert proof["status"] == "queued" and proof["failures"] == n and why in proof["payload"]["critique"], (answer, proof["payload"]["critique"])
        assert n < 6 or "do not fix the bug" in proof["payload"]["critique"]  # Otherwise "the checks failed" reads like a call to fix it.
    go(app, tmp_path, SHOWS)
    proof = task(client, run_id, "total-proof")
    assert proof["status"] == "done"
    added = sh(repo, "diff", "--name-only", "main", proof["work_branch"]).split()
    assert "tests/test_total.py" in added and first not in added  # The answer replaced the earlier one.


def test_the_tester_may_say_it_is_another_bug(client, app, tmp_path, repo):
    run_id = plan(client)
    go(app, tmp_path, SHOWS, "PROBLEMS:\n1. This is about something else.\nVERDICT: FAIL")
    assert task(client, run_id, "total-proof")["status"] == "queued" and task(client, run_id, "total")["attempt"] == 0
    assert "something else" in go(app, tmp_path, block("tests/test_other.py", SHOWS.split("\n", 1)[1].rsplit("=== END", 1)[0]))


@pytest.mark.parametrize("answer, why, extra", [
    (block("calc.py", CODE.format("sum(xs[1:]) + 0")), "bug-fixed: failed", {}),
    (block("calc.py", CODE.format("sum(xs)").replace("a + b", "a - b")), "pytest: failed", {}),  # test_old is excused, test_add is not.
    (block("tests/test_total.py", "def test_total():\n    pass\n"), "existing test", {}),
    (FIXED + block("tests/test_total.py", "def test_total():\n    pass\n"), "shows the bug and may not be changed", {"policy": {**PYTEST, "allow_test_edits": True}}),
])
def test_a_fix_that_is_none(client, app, tmp_path, repo, answer, why, extra):
    run_id = plan(client, part(files=()), **extra)
    go(app, tmp_path, SHOWS, PASS, answer)
    fix = task(client, run_id, "total")
    assert fix["status"] == "queued" and fix["failures"] == 1 and why in fix["payload"]["critique"], fix["payload"]["critique"]
    assert task(client, run_id, "total-proof")["status"] == "done"
    go(app, tmp_path, FIXED)
    assert task(client, run_id, "total")["status"] == "done"


@pytest.mark.parametrize("times, status", [(1, "done"), (2, "queued")])
def test_a_test_that_fails_now_and_then_is_run_again(client, app, tmp_path, repo, times, status):
    left, body = flaky(tmp_path)
    (repo / "tests" / "test_net.py").write_text(body.strip() + "\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "flaky")
    left.write_text("1")  # Fails once on the start commit too: that must not make it a known failure.
    run_id = plan(client)
    go(app, tmp_path, SHOWS)
    left.write_text("0")
    with app.state.db.transaction() as conn:
        base = conn.execute("SELECT checks FROM baselines").fetchone()[0]
    assert "test_old" in base and "test_sometimes" not in base
    go(app, tmp_path, PASS)
    left.write_text(str(times))
    go(app, tmp_path, FIXED)
    fix = task(client, run_id, "total")
    assert fix["status"] == status
    said = next(g for g in gates(client, run_id) if g["task_id"] == fix["task_id"] and g["check_name"] == "pytest")
    assert "test_sometimes" in said["output"] and said["known"] == (times == 1) and said["output"].startswith("Unsteady") == (times == 1)


def test_the_whole_may_hold_the_new_test_and_the_old_failure(client, app, tmp_path, repo):
    (repo / "names.py").write_text("def first(xs):\n    return xs[1]\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "another bug")
    run_id = plan(client, part(), part("first", ["names.py"]))
    other = (block("tests/test_first.py", "from names import first\n\n\ndef test_first():\n    assert first([1, 2]) == 1\n"), None, block("names.py", "def first(xs):\n    return xs[0]\n"))
    answers = {"Sub-loop total": (SHOWS, FIXED), "Sub-loop first": (other[0], other[2])}

    class Fitting(Runner):  # Whichever part comes next.
        async def generate(self, prompt, model, check):
            if "is this the bug" in prompt:
                return PASS
            return next(a for name, a in answers.items() if name in prompt)["You may not change it" in prompt]
    for _ in range(6):
        work(app, tmp_path, Fitting())
    work(app, tmp_path, Runner())
    whole = task(client, run_id, "combined")
    assert whole["status"] == "done", whole["payload"].get("critique")
    assert set(whole["allowed_files"]) == {"calc.py", "names.py", "tests/test_total.py", "tests/test_first.py"}
    assert rows(client, run_id, "combined")["pytest"]["known"] and "test_total_counts" in sh(repo, "show", f"{whole['work_branch']}:tests/test_total.py")


def test_waiting_and_models_belong_to_the_part(client, app, tmp_path, repo):
    first, bug = part("a", ["a.md"], bug=False), {**part(deps=["a"]), "role_models": {"tester": [{"provider_id": "ollama", "model": "judge:1"}]}}
    run_id = plan(client, first, bug, approve=False)
    held = client.get(f"/runs/{run_id}/loop-schema", headers=DASH).json()
    assert held["proofs"] == {"total": ["ollama on the PC: judge:1"]} and held["models"]["total"].keys() == {"developer"}
    assert client.post(f"/runs/{run_id}/loop-schema/approve", json={"digest": held["digest"]}, headers=DASH).is_success
    proof, fix = task(client, run_id, "total-proof"), task(client, run_id, "total")
    assert proof["payload"]["depends_on"] == ["a"] and fix["payload"]["depends_on"] == ["total-proof"]
    assert (proof["bug_step"], fix["bug_step"], proof["allowed_files"], fix["allowed_files"]) == ("test", "fix", None, ["calc.py"])


def test_only_a_pc_that_can_do_it_gets_any_part_of_the_run(client, app, tmp_path, repo):
    plan(client, part("docs", ["d.md"], bug=False), part(), hardware={"repo_merge": True})
    assert work(app, tmp_path, Runner()).task is None
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE nodes SET hardware = '{\"bug_proof\": true}'")
    assert work(app, tmp_path, Runner(block("d.md", "d\n"))).task is not None


def test_plans_that_could_never_show_a_bug_are_refused(client, app, tmp_path, repo):
    assert "needs a check that runs tests" in plan(client, code=409, policy={"checks": [{"name": "ruff"}]})
    run_id = client.get("/runs", headers=DASH).json()[0]["run_id"]

    def send(run, *parts):
        return client.post(f"/runs/{run}/loop-schema", headers=DASH, json={"run_id": run, "sub_loops": list(parts)}).json()["detail"]
    assert "another name" in send(run_id, part(), part("total-proof", ["x"], bug=False))
    plain = client.post("/runs", json={"topic": "r", "auto_fan_out": False}, headers=DASH).json()["run_id"]
    assert "needs a repo" in send(plain, part())


def offer(client, one):
    client.post("/nodes/register", headers=WORKER, json={"node_id": "pc", "roles": ["developer", "tester"], "hardware": {
        "bug_proof": True, "projects": {"demo": {"checks": ["test", "lint"], "apart": False, **({"one": True} if one else {})}}}})
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)  # Registering turns it off.


OWN = {"checks": [{"name": "project:test"}, {"name": "project:lint"}]}


def test_a_project_uses_the_owners_command_for_one_file(client, app, tmp_path, repo):
    (repo / "lint.py").write_text("import pathlib, sys\nsys.exit('tab' if any('\\t' in p.read_text() for p in pathlib.Path('tests').glob('*.py')) else 0)\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "lint")
    setting = Project(where="here", keep=["kept"], one=f'"{PY}" -m pytest -q -p no:cacheprovider {{file}}', checks={
        "test": {"command": f'"{PY}" -m pytest -q -p no:cacheprovider'}, "lint": {"command": f'"{PY}" lint.py', "tests": False}})
    import asyncio
    import json
    asyncio.run(Place(tmp_path / "repos", "demo", setting).install())
    projects = json.dumps({"demo": setting.model_dump()})
    enable(client, roles=("developer", "tester"))
    offer(client, one=False)
    repo_id = register(client)
    run_id = repo_run(client, repo_id, policy=OWN, auto_fan_out=False, max_retries=4)
    body = {"run_id": run_id, "requires_approval": False, "sub_loops": [part()]}
    assert "no PC has a command for that" in client.post(f"/runs/{run_id}/loop-schema", headers=DASH, json=body).json()["detail"]
    offer(client, one=True)
    assert client.post(f"/runs/{run_id}/loop-schema", headers=DASH, json=body).is_success
    offer(client, one=False)  # It took the command away meanwhile.
    assert work(app, tmp_path, Runner(), projects=projects).task is None
    offer(client, one=True)
    # The project's lint counts already now: the fix could not mend a test it may not touch.
    asked = go(app, tmp_path, SHOWS.replace("    assert", "\tassert"), projects=projects)
    assert "-m pytest -q -p no:cacheprovider {file}" in asked and "project:lint" in task(client, run_id, "total-proof")["payload"]["critique"]
    go(app, tmp_path, SHOWS, projects=projects)
    assert set(rows(client, run_id, "total-proof")) == {"project:lint", "bug-shown"}
    go(app, tmp_path, PASS, FIXED, projects=projects)
    assert task(client, run_id, "total")["status"] == "done"
    done = rows(client, run_id, "total")
    assert done["project:test"]["known"] and done["bug-fixed"]["status"] == done["project:lint"]["status"] == "passed"


def test_the_gate_wants_both_results_and_believes_no_excuse_it_cannot_check(client, app, tmp_path, repo, monkeypatch):
    from worker_node.repo_task import RepoTask
    real = RepoTask.verify
    run_id = plan(client)
    go(app, tmp_path, SHOWS, PASS)

    async def without(self, head):
        return [r for r in await real(self, head) if r.name != "bug-fixed"]
    monkeypatch.setattr(RepoTask, "verify", without)
    go(app, tmp_path, FIXED)
    assert task(client, run_id, "total")["status"] != "done" and not rows(client, run_id, "total")
    monkeypatch.setattr(RepoTask, "verify", real)
    with app.state.db.transaction() as conn:  # Whatever a worker says failed before, the record of the start commit decides.
        conn.execute("UPDATE baselines SET checks = '[]'")
        conn.execute("UPDATE tasks SET status = 'queued', stage = 'FAN_OUT', lease_id = NULL, not_before = NULL WHERE bug_step = 'fix'")
        conn.execute("DELETE FROM leases")
    go(app, tmp_path, FIXED)
    fix = task(client, run_id, "total")
    assert fix["status"] == "queued" and "test_old" in fix["payload"]["critique"]


# What the programs really printed on 2026-12-29, shortened.
MOCHA = "  blocks\n    1) digs a block\n    \u2713 ok\n\n  1 passing (4ms)\n  2 failing\n\n  1) blocks\n       digging\n         digs a block:\n\n      AssertionError: x\n\n  2) top level:\n     Error: no: way\n"
JEST = "FAIL j/a.test.js\n  \u25cf blocks \u203a digs a block\n\n    x\n\n  \u25cf top level\n\n    y\n\nTests:       2 failed, 1 passed, 3 total\n"
VITEST = " FAIL  v/a.test.mjs > blocks > digs a block\nx\n FAIL  v/a.test.mjs > top level\ny\n Test Files  1 failed (1)\n      Tests  2 failed | 1 passed (3)\n"
NODE = "\u2716 blocks (2.0ms)\n\u2139 fail 1\n\n\u2716 failing tests:\n\ntest at n/a.test.js:3:2\n\u2716 digs a block (0.9ms)\n  x\n"
TAP = "    not ok 1 - digs a block\n      ---\n      duration_ms: 1\n      failureType: 'testCodeFailure'\n      ...\nnot ok 1 - blocks\n  ---\n  failureType: 'subtestsFailed'\n  ...\n# fail 1\n"


@pytest.mark.parametrize("text, names", [
    ("FAILED tests/a.py::test_p[a b] - assert 1\nERROR tests/a.py::test_f - ValueError\n1 failed, 2 passed, 1 error in 0.11s\n", ["tests/a.py::test_p[a b]", "tests/a.py::test_f"]),
    ("==== 3 failed in 75.10s (0:01:15) ====\nFAILED tests/a.py::test_p\n", None),  # Two are missing: never guess.
    (MOCHA, ["blocks digging digs a block", "top level"]), (MOCHA.replace("2 failing", "3 failing"), None),
    (JEST, ["blocks \u203a digs a block", "top level"]), (JEST + "  \u25cf Test suite failed to run\n", None),
    (VITEST, ["v/a.test.mjs > blocks > digs a block", "v/a.test.mjs > top level"]), (VITEST + " FAIL  v/bad.test.mjs [ v/bad.test.mjs ]\n", None),
    (NODE, ["digs a block"]), (TAP, ["digs a block"]),
    ("test t::a ... FAILED\ntest t::b ... ok\ntest result: FAILED. 1 passed; 1 failed; 0 ignored\n", ["t::a"]),
    ("--- FAIL: TestA (0.00s)\n    --- FAIL: TestA/sub_b (0.00s)\nFAIL\n", ["TestA", "TestA/sub_b"]), ("FAIL\tx [build failed]\n", None),
    ("segmentation fault", None), ("5 passed in 0.1s", None),
])
def test_the_names_of_failing_tests(text, names):
    assert test_output.failures(text.replace("\n", "\r\n")) == names


@pytest.mark.parametrize("text, crash", [("E       assert 2 == 3\n", False), (">   assert total([1]) == 1\nE       KeyError: 'x'\n", True), ("E   Failed: DID NOT RAISE <class 'ValueError'>\n", False),
                                         ("  1) a b:\n     Error: Unsupported brand channel name\n", True), ("AssertionError [ERR_ASSERTION]: x", False), ("  Expected: 2\n  Received: 1\n", False)])
def test_a_crash_is_told_from_a_failed_check(text, crash):
    assert test_output.crashed(text) == crash


def test_the_tester_is_warned_when_the_test_only_crashed(client, app, tmp_path, repo):
    plan(client)
    go(app, tmp_path, block("tests/test_total.py", "from calc import total\n\n\ndef test_total():\n    assert total(None) == 3\n"))
    assert "Take care: it ended in an error" in go(app, tmp_path, PASS)


def test_the_command_for_one_file(tmp_path):
    with pytest.raises(ValueError, match="{file}"):
        Project(checks={"test": {"command": "npm test"}}, one="npx mocha")
    repo = make_repo(tmp_path)
    assert project_suggest.suggest(repo)["one"] == ".venv/bin/python -m pytest -q {file}" and project_suggest.some_test(repo, "HEAD") == "tests/test_calc.py"
    for tool, command in (("mocha", "npx --no-install mocha --exit {file}"), ("vitest", "npx --no-install vitest run {file}"), ("tap", "")):
        (repo / "package.json").write_text('{"scripts": {"test": "x"}, "devDependencies": {"%s": "1"}}' % tool)
        sh(repo, "add", "-A")
        sh(repo, "commit", "-qm", tool)
        assert project_suggest.suggest(repo)["one"] == command


def test_an_ordinary_part_is_not_excused_for_old_failures(client, app, tmp_path, repo, monkeypatch):
    from worker_node.repo_task import RepoTask
    monkeypatch.setattr(RepoTask, "failing", lambda self, results: {"pytest": ["tests/test_calc.py::test_old"]})  # A worker that claims it.
    run_id = plan(client, part("other", bug=False), part(deps=("other",)))
    go(app, tmp_path, FIXED)
    with app.state.db.transaction() as conn:
        assert "test_old" in conn.execute("SELECT checks FROM baselines").fetchone()[0]
    assert task(client, run_id, "other")["status"] == "queued" and not any(g["known"] for g in gates(client, run_id))
    assert "written before the fix" not in task(client, run_id, "other")["payload"]["critique"]


def test_a_worker_that_does_not_say_what_it_changed_proves_nothing(client, app, tmp_path, repo, monkeypatch):
    from worker_node.client import CoordinatorClient
    real = CoordinatorClient.gate

    async def silent(self, task_id, lease_id, head, results, changed, failing):
        assert changed == ["tests/test_total.py"]
        said.append(1)
        return await real(self, task_id, lease_id, head, results, [], failing)
    said = []
    monkeypatch.setattr(CoordinatorClient, "gate", silent)
    run_id = plan(client)
    go(app, tmp_path, SHOWS)
    assert task(client, run_id, "total-proof")["status"] != "done" and not gates(client, run_id) and said


@pytest.mark.parametrize("which, says, runs, status, failing", [
    ("steady", ["", "x"], 1, "passed", None),  # A check that passes is not run again.
    ("steady", ["old"], 1, "failed", ["old"]),
    ("steady", ["new", "", "new"], 3, "failed", ["new"]),
    ("twice", ["new", ""], 2, "passed", None),
    ("twice", ["new old", "old"], 2, "failed", ["old"]),
])
def test_how_often_a_check_runs(which, says, runs, status, failing):
    import asyncio
    from types import SimpleNamespace

    from coordinator.gate_models import CheckResult, CheckSpec
    from worker_node import bug_test
    left, ran = list(says), []

    async def check(spec, head, only=None):
        ran.append(left.pop(0))
        return CheckResult(name="pytest", status="failed" if ran[-1] else "passed", exit_code=int(bool(ran[-1])), duration_seconds=0, output="x", failing=ran[-1].split() or None)
    job = SimpleNamespace(check=check, projects=None, repo=SimpleNamespace(known={"pytest": ["old"]}, root_path="demo"))
    result = asyncio.run(getattr(bug_test, which)(job, CheckSpec(name="pytest"), "a" * 40))
    assert (len(ran), result.status, result.failing) == (runs, status, failing)


def js(file, code):
    import json
    import subprocess
    path = json.dumps(str(Path(__file__).resolve().parents[1] / "dashboard" / file))
    return json.loads(subprocess.run(["node", "-e", f"const M = require({path}); console.log(JSON.stringify({code}))"], capture_output=True, text=True, check=True, timeout=30).stdout)


def test_the_approval_card_says_what_a_bug_part_sets_in_motion():
    held = ('{digest: "x", repo: {name: "d", base_ref: "main", checks: []}, proofs: {b: ["m1", "m2"]}, models: {}, '
            'schema: {sub_loops: [{sub_loop_id: "a", goal: "g"}, {sub_loop_id: "b", goal: "g", fixes_bug: true}]}}')
    plain, bug = js("plan-card.js", f"M.model({held}).parts.map((p) => p.lines.join(' '))")
    assert "bug" not in plain
    assert "must fail on the code as it is" in bug and "A tester (m1, then m2) says whether" in bug and "may add new test files, and nothing else" in bug


def test_why_a_bug_run_stopped():
    tasks = '[{task_id: "p", role: "developer", bug_step: "test", status: "failed", failures: 3, payload: {}}]'
    gate = '{task_id: "p", attempt: 3, check_name: "bug-shown", status: "failed", known: false, output: "The new test passes on the code as it is.\\n\\nx"}'
    why = js("story.js", f"M.reason({{stage: 'BLOCKED', tasks: {tasks}}}, [{gate}], [])")
    assert "No test was found that shows this bug" in why["text"] and why["text"].endswith("The new test passes on the code as it is.")
    # A failure that was there before is not named as the reason.
    old = '{task_id: "f", attempt: 1, check_name: "pytest", status: "failed", known: true, output: "FAILED t.py::old"}'
    assert js("story.js", f"M.lastFailure([{old}], {{task_id: 'f'}})") is None


def test_an_optional_check_that_newly_fails_is_not_called_an_old_failure(client, app, tmp_path, repo):
    (repo / "x.js").write_text("ok = 1\n")
    (repo / "ruff.toml").write_text("")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "x")
    run_id = plan(client, part(roles=("developer", "tester"), files=()), policy={"checks": [{"name": "node-check"}, {"name": "pytest", "required": False}]})
    go(app, tmp_path, SHOWS, PASS, block("calc.py", CODE.format("sum(xs)").replace("a + b", "a - b")))
    assert task(client, run_id, "total")["status"] == "done"
    read = go(app, tmp_path, PASS)
    assert "- pytest: failed" in read and "only in tests that failed before" not in read
