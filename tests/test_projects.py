"""A repo's own install and test commands: where they run, what a task may not change, and what counts as a pass."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import DASH, WORKER
from repo_helpers import BAD, GOOD, Runner, block, gates, make_repo, register, sh, work

from coordinator.gate_models import CheckSpec, StopHookPolicy
from worker_node import box, edits, project_files, projects, test_list
from worker_node.checks import CheckUnavailable
from worker_node.project_suggest import suggest
from worker_node.projects import Place, Project, passed_tests

ROOT = Path(__file__).resolve().parents[1]
PY = Path(sys.executable).as_posix()


def project(where="here", install=(), keep=("kept",), **checks):
    return Project(where=where, install=list(install), keep=list(keep),
                   checks={n: c if isinstance(c, dict) else {"command": c} for n, c in (checks or {"test": f'"{PY}" t.py'}).items()})


def add(repo, **files):
    for name, text in files.items():
        path = repo / name.replace("__", "/").replace("_dash_", "-").replace("_dot_", ".")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, newline="")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "more")
    return sh(repo, "rev-parse", "HEAD")


def install(place):
    return asyncio.run(place.install())


def check(place, head, name="test"):
    return asyncio.run(place.check(name, head))


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repos")


def test_a_check_sees_one_commit_and_what_was_installed(repo, tmp_path):
    first = add(repo, t_dot_py="import os; print(open('calc.py').read()); print(os.path.exists('kept/lib'), os.path.exists('junk')); open('junk', 'w'); print('3 passed')",
                setup_dot_py2="import os; os.makedirs('kept', exist_ok=True); open('kept/lib', 'w')")
    place = Place(tmp_path / "repos", "demo", project(install=[f'"{PY}" setup.py2']))
    before = check(place, first)
    assert before.status == "error" and "not installed on this PC" in before.output
    install(place)
    (repo / "calc.py").write_text("not committed")
    found = check(place, first)
    assert found.status == "passed" and found.name == "project:test" and "return a - b" in found.output and "True False" in found.output
    assert "True False" in check(place, first).output  # What the check wrote is gone, what was installed is not.
    second = add(repo, calc_dot_py="second")
    assert "second" in check(place, second).output and "return a - b" in check(place, first).output
    other = Place(tmp_path / "repos", "demo", project(install=["other"]))
    assert not other.ready  # Changed commands are installed again before they count.


@pytest.mark.parametrize("code, status", [("print('0 passing')", "error"), ("print('all good')", "error"), ("print('12 passing'); raise SystemExit(1)", "failed"),
                                          ("print('\\x1b[32m  12 passing\\x1b[0m')", "passed")])
def test_a_run_without_tests_is_not_a_pass(repo, tmp_path, code, status):
    head = add(repo, t_dot_py=code)
    place = Place(tmp_path / "repos", "demo", project())
    install(place)
    assert check(place, head).status == status


def test_a_check_that_runs_no_tests_only_needs_to_end_well(repo, tmp_path):
    head = add(repo, t_dot_py="print('clean')")
    place = Place(tmp_path / "repos", "demo", project(lint={"command": f'"{PY}" t.py', "tests": False}))
    install(place)
    assert check(place, head, "lint").status == "passed" and check(place, head, "other").status == "error"


def test_a_check_gets_no_token_and_a_failed_installation_does_not_count(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "secret-token-1")
    head = add(repo, t_dot_py="import os; print(dict(os.environ)); print('1 passed')", bad_dot_py="print('no network'); raise SystemExit(3)")
    place = Place(tmp_path / "repos", "demo", project())
    install(place)
    assert "secret-token-1" not in check(place, head).output
    broken = Place(tmp_path / "repos", "demo", project(install=[f'"{PY}" bad.py']))
    with pytest.raises(CheckUnavailable, match="no network"):
        install(broken)
    assert not broken.ready and not place.ready


def test_changed_package_lists_are_mentioned(repo, tmp_path):
    head = add(repo, t_dot_py="print('1 passed')", package_dot_json="{}")
    place = Place(tmp_path / "repos", "demo", project())
    install(place)
    assert "Note:" not in check(place, head).output
    assert "differs from what is installed" in check(place, add(repo, package_dot_json='{"a": 1}')).output


def test_what_counts_as_passed_tests():
    for text, count in (("  55 passing (56s)\n  1 pending", 55), ("==== 3 passed, 1 warning in 0.1s ====", 3), ("# tests 4\n# pass 4\n# fail 0", 4), ("\u2139 pass 7\n", 7),
                        ("Tests:       2 failed, 9 passed, 11 total", 9), ("ok  \texample.com/a\t0.01s\n?   \tb\t[no test files]", 1), ("test result: ok. 0 passed; 0 failed", 0), ("ok", 0), ("", 0)):
        assert passed_tests(text) == count, text


def test_emptying_a_place_never_follows_a_link(tmp_path):
    outside, place = tmp_path / "outside", tmp_path / "place"
    (outside / "deep").mkdir(parents=True)
    (outside / "mine.txt").write_text("x")
    for name in ("a/b", "kept/x", "p/kept"):
        (place / name).mkdir(parents=True)
        (place / name / "f").write_text("x")
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(place / "a" / "link"))
    else:
        (place / "a" / "link").symlink_to(outside)
        (place / "kept2").symlink_to(outside)
    project_files.empty(place, ["kept", "kept2"])
    assert sorted(p.relative_to(place).as_posix() for p in place.rglob("*")) == ["kept", "kept/x", "kept/x/f", "p", "p/kept", "p/kept/f"]
    assert (outside / "mine.txt").exists()


def test_the_files_come_from_git_as_they_were_committed(repo):
    sh(repo, "config", "core.autocrlf", "false")
    head = add(repo, a_dot_txt="one\r\ntwo\n", _dot_gitattributes="tests export-ignore\n")
    files = {f.path: f for f in project_files.read(repo, head)}
    assert files["a.txt"].data == b"one\r\ntwo\n" and "tests/test_calc.py" in files


def test_an_agent_may_not_change_what_the_checks_mean(tmp_path):
    change = edits.Edits(write={"package.json": "{}"})
    edits.apply(tmp_path, change, [], {"package.json"}, False)
    for name in ("package.json", "sub/vitest.config.ts", ".mocharc.yml", "Makefile"):
        with pytest.raises(edits.EditRejected, match="controls the automatic checks"):
            edits.apply(tmp_path, edits.Edits(write={name: "x"}), [], {name}, False, project=True)


def test_names_of_checks():
    CheckSpec(name="project:test"), CheckSpec(name="ruff")
    for bad in ("project:", "project:Te st", "project:a;b", "other", "project:" + "a" * 25):
        with pytest.raises(ValueError):
            CheckSpec(name=bad)
    with pytest.raises(ValueError):
        StopHookPolicy(checks=[{"name": "project:test"}, {"name": "project:test"}])
    with pytest.raises(ValueError):
        projects.parse('{"demo": {"checks": {"test": {"command": "a\\nb"}}}}')


def test_only_names_leave_the_pc(repo, tmp_path):
    root, setting = tmp_path / "repos", json.dumps({"demo": project().model_dump(), "gone": project().model_dump()})
    assert projects.public(setting, root) == {"demo": {"checks": [], "apart": False, "one": False}}
    install(Place(root, "demo", project()))
    assert projects.public(setting, root) == {"demo": {"checks": ["test"], "apart": False, "one": False}} and projects.public(None, None) == {}


def test_suggestions(tmp_path):
    repo = make_repo(tmp_path / "repos", "py")
    assert suggest(repo)["checks"] == {"test": ".venv/bin/python -m pytest -q"} and suggest(repo, False)["install"][0] == "python -m venv .venv"
    add(repo, package_dot_json=json.dumps({"engines": {"node": ">=22"}, "scripts": {"lint": "standard", "test": "mocha"}}),
        _dot_github__workflows__ci_dot_yml="steps:\n  - run: npm i && npm run lint\n  - run: |\n      other\n")
    found = suggest(repo)
    assert found["install"] == ["npm install --no-audit --no-fund"] and found["checks"] == {"*lint": "npm run lint", "test": "npm test"}
    assert found["notes"] == ["It asks for Node >=22.", "Tests found in its files: 1."] and found["pipeline"] == ["npm i && npm run lint"]
    add(repo, package_dot_json=json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}), package_dash_lock_dot_json="{}")
    assert suggest(repo)["checks"] == {}


# --- the separate Linux box, with a stand-in for wsl.exe that runs the box's own script here ---

@pytest.fixture
def linux(tmp_path, monkeypatch):
    if os.name == "nt" or not shutil.which("bash"):
        pytest.skip("the box's script needs Linux")
    text = (ROOT / "worker_app" / "box_setup.sh").read_text(encoding="utf-8")
    place = tmp_path / "place"
    place.write_text(text.split("<<'PLACE'\n")[1].split("\nPLACE\n")[0].replace("@VERSION@", box.VERSION)
                     .replace("/home/agent/projects", str(tmp_path / "box")).replace("/opt/node/bin", str(Path(sys.executable).parent))
                     .replace('[ "$(id -u)" != 0 ]', "true")  # These tests may run as root.
                     .replace('pkill -KILL -u "$(id -u)"', f"touch {tmp_path}/stopped"))
    place.chmod(0o755)
    wsl = tmp_path / "bin" / "wsl.exe"
    wsl.parent.mkdir()
    wsl.write_text(f'#!/bin/bash\n[ "$1 $2 $3 $4" = "-d AgentBox -u agent" ] || exit 9\nshift 8\nexec {place} "$@"\n')
    wsl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{wsl.parent}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def test_strangers_code_runs_in_the_box(linux, repo, monkeypatch):
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "secret-token-1")
    head = add(repo, t_dot_py="import os, sys; print(sys.argv[1:], os.getcwd(), sorted(os.environ)); print(os.path.exists('node_modules/x'), os.path.exists('old')); open('old', 'w'); print('2 passed')",
               i_dot_py="import os; os.makedirs('node_modules/x/empty')")
    place = Place(linux / "repos", "demo", project("apart", ["python i.py"], ("node_modules",), test='python t.py "a b" $HOME ;ls'))
    install(place)
    found = check(place, head)
    assert found.status == "passed", found.output
    assert "['a b', '$HOME', ';ls']" in found.output and str(linux / "box") in found.output and "secret" not in found.output and "WORKER" not in found.output
    assert "True False" in check(place, head).output and (linux / "stopped").exists() and not (linux / "repos" / ".agent-projects" / place.name).exists()
    assert (linux / "box" / place.name / "work" / "node_modules" / "x" / "empty").is_dir()
    place.clear()
    assert not (linux / "box" / place.name).exists()


def test_plain_pytest_never_runs_the_code_of_strangers_outside_the_box(tmp_path, repo):
    from worker_node import checks
    ran = tmp_path / "ran"
    head = add(repo, tests__test_x_dot_py=f"open({ran.as_posix()!r}, 'w')\ndef test_x(): pass\n")
    tree = SimpleNamespace(main=repo, path=repo, tracked=lambda: ["tests/test_x.py"], head=lambda: head, dirty=lambda: False)
    for where in ("apart", "here"):
        setting = json.dumps({"demo": project(where, test="python t.py").model_dump()})
        found = asyncio.run(checks.run_check(CheckSpec(name="pytest"), tree, head, setting))
        assert (found.status == "error", ran.exists()) == (where == "apart", where == "here"), found.output


def test_nothing_enters_a_box_that_is_not_apart(linux, repo, monkeypatch):
    head, place = add(repo, t_dot_py="print('1 passed')"), Place(linux / "repos", "demo", project("apart", test="python t.py"))
    install(place)
    script = linux / "place"
    script.write_text(script.read_text().replace('echo "$out"; exit', 'echo "$out Windows-drives"; exit'))
    found = check(place, head)
    assert found.status == "error" and "not apart from Windows: Windows-drives" in found.output


def test_without_a_box_nothing_runs(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(box.shutil, "which", lambda name: None)
    with pytest.raises(box.NoBox, match="WSL is not installed"):
        install(Place(tmp_path / "repos", "demo", project("apart")))


def test_the_setup_script_is_valid():
    if not shutil.which("bash") or os.name == "nt":
        pytest.skip("needs bash")
    assert subprocess.run(["bash", "-n", str(ROOT / "worker_app" / "box_setup.sh")]).returncode == 0


# --- the coordinator: names only ---

def told(client, node, **projects_of):
    client.post("/nodes/register", json={"node_id": node, "roles": ["developer"], "hardware": {"desk": 2, "repos": ["demo"], "repo_listing": True, "projects": projects_of}}, headers=WORKER)
    client.post(f"/nodes/{node}/compute", json={"enabled": True}, headers=DASH)
    client.patch(f"/nodes/{node}/roles", json={"roles": ["developer"]}, headers=DASH)


def start(client, repo_id, *checks):
    return client.post("/runs", json={"topic": "Fix add in calc.py", "repo_id": repo_id, "stop_hook_policy": {"checks": [{"name": c} for c in checks]}}, headers=DASH)


def test_a_run_goes_only_to_a_pc_that_has_its_checks(client):
    told(client, "one")
    repo_id = register(client)
    refused = start(client, repo_id, "project:test")
    assert refused.status_code == 409 and "no PC offers project:test" in refused.text
    told(client, "two", demo={"checks": ["lint", "test", "Bad name;"], "apart": True})
    assert client.get("/repos", headers=DASH).json()[0]["project_checks"] == []  # One unusable name: nothing of it is believed.
    told(client, "two", demo={"checks": ["lint", "test"], "apart": True})
    shown = client.get("/repos", headers=DASH).json()[0]
    assert shown["project_checks"] == ["project:lint", "project:test"] and shown["apart"] is True
    assert start(client, repo_id, "project:other").status_code == 409
    assert "separate Linux box" in start(client, repo_id, "project:test", "pytest").text
    run = start(client, repo_id, "project:test", "ruff")
    assert run.status_code == 201, run.text
    claim = lambda node: client.post("/tasks/claim", json={"node_id": node, "repos": ["demo"]}, headers=WORKER).json()  # noqa: E731
    assert claim("one")["task"] is None
    given = claim("two")
    assert given["repo"]["policy"]["checks"][0]["name"] == "project:test"


def test_a_repo_run_with_its_own_check_from_start_to_finish(client, app, tmp_path):
    repo = make_repo(tmp_path / "repos")
    add(repo, t_dot_py="import calc\nassert calc.add(2, 3) == 5\nprint('1 passed')\n", package_dot_json="{}")
    asyncio.run(Place(tmp_path / "repos", "demo", project()).install())
    setting = json.dumps({"demo": project().model_dump()})
    told(client, "pc", **projects.public(setting, tmp_path / "repos"))
    run_id = start(client, register(client), "project:test").json()["run_id"]
    work(app, tmp_path, Runner(BAD), projects=setting)
    first = gates(client, run_id)
    assert first[0]["check_name"] == "project:test" and first[0]["status"] == "failed" and "AssertionError" in first[0]["output"]
    work(app, tmp_path, Runner(GOOD + block("package.json", "{}\n")), projects=setting)
    with app.state.db.transaction() as conn:
        assert "controls the automatic checks" in conn.execute("SELECT payload FROM tasks").fetchone()["payload"]
    assert len(gates(client, run_id)) == 1
    work(app, tmp_path, Runner(GOOD), projects=setting)
    assert gates(client, run_id)[-1]["status"] == "passed"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_what_the_pages_offer():
    def js(file, code):
        path = json.dumps(str(ROOT / file))
        return json.loads(subprocess.run(["node", "-e", f"const M = require({path}); console.log(JSON.stringify({code}))"], capture_output=True, text=True, check=True, timeout=30).stdout)
    fixed, own = '["pytest", "ruff"]', '[{project_checks: ["project:lint", "project:test"], apart: true}]'
    assert js("dashboard/model-lists.js", f"M.offeredChecks({own}, {fixed})") == ["project:lint", "project:test", "ruff"]
    assert js("dashboard/model-lists.js", f"M.startChecks({own}, ['pytest'], {fixed})") == ["project:lint", "project:test"]
    assert js("dashboard/model-lists.js", f"[M.startChecks([{{}}], [], {fixed}), M.startChecks([], ['ruff'], {fixed})]") == [["pytest"], []]
    p = '{repo: "a", where: "apart", there: true, ready: true, install: ["npm ci"], keep: ["node_modules"], checks: {lint: {command: "npm run lint", tests: false, minutes: 5}}, tried: {lint: {status: "failed", seconds: 3}}}'
    assert js("worker_app/projects.js", f"M.lines({p})") == ["a: separate Linux box, installed", ["lint: npm run lint (fails, 3 s)"]]
    assert js("worker_app/projects.js", f"M.form({p})") == {"install": "npm ci", "checks": "*lint = npm run lint", "keep": "node_modules", "one": "", "minutes": 5}
    p = p.replace("tried: {", 'one: "mocha {file}", tried: {"one test file": {status: "error", seconds: 1}, ')
    assert js("worker_app/projects.js", f"[M.lines({p})[1][1], M.form({p}).one]") == ["one test file: mocha {file} (cannot run, 1 s)", "mocha {file}"]


# --- the panel's section ---

class Store:
    """As much of worker_app.settings.Store as the section uses."""
    def __init__(self, root, checks=True):
        from types import SimpleNamespace
        self.choices = SimpleNamespace(repos_root=str(root), allow_checks=checks, projects={})

    def save(self, **values):
        vars(self.choices).update(values)


class Work:
    text, running = "", False

    def _run(self, job, *args):
        self.said = job(*args)


def section(tmp_path, **options):
    setup = pytest.importorskip("worker_app.project_setup")
    store, work, told = Store(tmp_path / "repos", **options), Work(), []
    return setup.ProjectSetup(store, work, lambda: told.append(1)), store, work, told


FIELDS = {"repo": "demo", "where": "here", "install": "", "checks": f'*lint = "{PY}" lint.py\ntest = "{PY}" t.py', "keep": "kept", "minutes": "5"}


def test_the_panel_installs_tries_and_offers_a_project(repo, tmp_path):
    add(repo, t_dot_py="print('1 passed')", lint_dot_py="raise SystemExit(1)")
    panel, store, work, told_worker = section(tmp_path)
    panel.actions()["/projects/add"](FIELDS)
    assert "Not passed on its newest commit: lint" in work.said and told_worker == [1]
    shown = panel.state()["projects"][0]
    assert shown["ready"] and shown["tried"]["test"]["status"] == "passed" and shown["tried"]["lint"]["status"] == "failed"
    assert projects.public(json.dumps(store.choices.projects), tmp_path / "repos")["demo"]["checks"] == ["lint", "test"]
    assert panel.actions()["/projects/look"]({"repo": "demo"})["found"]["checks"]
    panel.actions()["/projects/add"]({**FIELDS, "one": f'"{PY}" -m pytest -q {{file}}'})
    tried = panel.state()["projects"][0]["tried"]["one test file"]  # Tried on a test file the project has. That one fails here.
    assert tried["status"] == "failed", tried
    assert tried["output"].startswith("tests/test_calc.py") and "test_add" in tried["output"]
    assert projects.public(json.dumps(store.choices.projects), tmp_path / "repos")["demo"]["one"] is True
    panel.actions()["/projects/remove"]({"repo": "demo"})
    assert store.choices.projects == {} and panel.state()["projects"] == [] and told_worker == [1, 1, 1]


@pytest.mark.parametrize("change, words", [({"repo": "../x"}, "Choose one of the repos"), ({"minutes": "long"}, "number from 1 to 60"), ({"minutes": "99"}, "Minutes"),
                                           ({"checks": "npm test"}, "name = command"), ({"checks": ""}, "one to four"), ({"checks": "a = b\na = c"}, "twice"),
                                           ({"checks": "Big Name = x"}, "small letters"), ({"where": "x"}, "where it runs"), ({"one": "npx mocha"}, "with {file} where"), ({"keep": "../up"}, "plain names")])
def test_the_panel_says_what_is_wrong(repo, tmp_path, change, words):
    panel, store, work, _ = section(tmp_path)
    with pytest.raises(ValueError, match=words):
        panel.actions()["/projects/add"]({**FIELDS, **change})
    assert store.choices.projects == {}


def test_the_panel_needs_the_permission_and_the_box(repo, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="allow checks"):
        section(tmp_path, checks=False)[0].actions()["/projects/add"](FIELDS)
    monkeypatch.setattr(box.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="Linux box is needed first: WSL is not installed"):
        section(tmp_path)[0].actions()["/projects/add"]({**FIELDS, "where": "apart"})


# --- what a developer model is told about the tests ---

def test_names_of_tests_with_their_lines():
    assert test_list.names("test_a.py", "import x\n\nasync def test_one():\n    pass\ndef helper(): pass\nclass T:\n    def test_two(self): pass\n") == [(3, "test_one"), (7, "test_two")]
    assert test_list.names("a.test.ts", "describe('game', () => {\n  it.only(\"has a 'name'\", x)\n  it(`v${v}`, y)\n  exit('no')\n})") == [(1, "game"), (2, "has a 'name'"), (3, "v${v}")]
    assert test_list.names("a_test.go", "func TestA(t *testing.T) {}\nfunc other() {}") == [(1, "TestA")]
    assert test_list.names("tests/a.rs", "#[tokio::test]\nasync fn works() {}\nfn no() {}") == [(2, "works")]
    assert test_list.names("tests/data.json", "it('x')") == []


def test_only_tests_about_the_work_are_listed_and_there_is_a_limit(repo):
    many = "".join(f"def test_calc_{i}(): pass\n" for i in range(30))
    add(repo, tests__test_other_dot_py="def test_weather(): pass\n", tests__test_big_dot_py="import calc\n" + many + "def test_subtract_numbers(): pass\n")
    files = sh(repo, "ls-files").splitlines()
    text = test_list.related(repo, files, ["calc.py"], "Correct how it subtracts numbers in calc.py", 9_000)
    assert "tests/test_big.py (31 tests, 8 shown)" in text and "line 32: test_subtract_numbers" in text and "weather" not in text and len(text) < 2_700
    assert test_list.related(repo, files, ["calc.py"], "x", 100) == "" and test_list.related(repo, [], [], "x", 9_000) == ""


def test_the_developer_reads_which_checks_run_and_which_tests_exist(client, app, tmp_path):
    repo = make_repo(tmp_path / "repos")
    add(repo, t_dot_py="print('1 passed')", tests__test_calc_dot_py="import calc\n\ndef test_add():\n    assert calc.add(1, 1) == 2\n")
    asyncio.run(Place(tmp_path / "repos", "demo", project()).install())
    setting = json.dumps({"demo": project().model_dump()})
    told(client, "pc", **projects.public(setting, tmp_path / "repos"))
    start(client, register(client), "project:test", "ruff")
    runner = Runner(GOOD)
    work(app, tmp_path, runner, projects=setting)
    prompt = runner.prompts[0]
    assert "- test: `" in prompt and "- ruff: finds mistakes" in prompt and "tests/test_calc.py\n  line 3: test_add" in prompt
