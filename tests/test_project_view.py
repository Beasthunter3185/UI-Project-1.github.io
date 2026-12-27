"""What the agents see of a project: AGENTS.md, a planner's looks into the repo, and suggested answers."""
import json

import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, Runner, detail, enable, make_repo, register, repo_run, sh, work
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_tab import js
from test_schematic_local import PC
from test_schematics import call, generate, last, plan_step, planner, session

from coordinator import project_rules, repo_looks
from worker_node import planning_looks

ASK = "=== READ: calc.py ===\n=== SEARCH: def add ==="
RULES = "Every function needs a docstring."


@pytest.fixture
def repo(tmp_path):
    path = make_repo(tmp_path / "repos")
    (path / "AGENTS.md").write_text(RULES + "\n")
    (path / ".env").write_text("TOKEN=hunter2\n")
    (path / "server.pem").write_text("hunter2\n")
    sh(path, "add", "-A", "-f")
    sh(path, "commit", "-q", "-m", "rules")
    (path / "calc.py").write_text("UNSAVED = 1\n")  # The operator's own unsaved change.
    return path


def worker_on(client, **hardware):
    client.post("/nodes/register", headers=WORKER, json={
        "node_id": "pc", "hardware": {"repo_listing": True, "repo_look": True, **hardware}})
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    client.patch("/nodes/pc/roles", json={"roles": ["planner", "developer", "tester"]}, headers=DASH)


def planned(app, client, tmp_path, entry, allow_cloud_review=False, **extra):
    """A plan on the demo repo whose file names were read."""
    planner(client, entry)
    sid = session(client, plan=None, repo_id=register(client, allow_cloud_review=allow_cloud_review), **extra)
    work(app, tmp_path, Runner())
    return sid


# --- looks --------------------------------------------------------------------

def test_a_planner_on_the_pc_looks_first_and_then_answers(env, tmp_path, repo):
    app, client, cloud = env
    worker_on(client)
    sid = planned(app, client, tmp_path, PC)
    generate(client, sid), plan_step(app)
    first = Runner(ASK)
    work(app, tmp_path, first)
    assert RULES in first.prompts[0] and "=== READ:" in first.prompts[0]
    assert last(client, sid)["status"] == "pending"
    assert last(client, sid)["looked"] == ["read calc.py", "search def add"]
    work(app, tmp_path, Runner())  # The PC looks: no model is asked.
    plan_step(app)
    second = Runner("It subtracts.")
    work(app, tmp_path, second)
    assert "return a - b" in second.prompts[0] and "UNSAVED" not in second.prompts[0]  # The commit, not the folder.
    message = last(client, sid)
    assert message["status"] == "done" and message["content"] == "It subtracts." and not cloud.requests
    with app.state.db.transaction() as conn:  # The contents were only for this answer.
        assert [r["results"] for r in conn.execute("SELECT results FROM repo_looks")] == [""]


def test_a_cloud_planner_looks_only_with_the_repos_permission(env, tmp_path, repo):
    app, client, cloud = env
    worker_on(client)
    sid = planned(app, client, tmp_path, {"provider_id": provider(client)}, allow_cloud_review=True)
    cloud.script = [ASK, "Now I know."]
    generate(client, sid), plan_step(app)
    assert RULES in cloud.prompt(0) and plan_step(app) is False  # It waits for the PC.
    work(app, tmp_path, Runner())
    plan_step(app)
    assert "return a - b" in cloud.prompt(1) and last(client, sid)["content"] == "Now I know."


def test_consent_to_the_chat_is_no_consent_to_the_code(env, tmp_path, repo):
    app, client, cloud = env
    worker_on(client)
    sid = planned(app, client, tmp_path, {"provider_id": provider(client)}, allow_cloud=True)
    cloud.script = [ASK]
    generate(client, sid), plan_step(app)
    assert "Files in demo" in cloud.prompt(0)  # Names, as before.
    assert RULES not in cloud.prompt(0) and "You may look into the repo" not in cloud.prompt(0)
    assert last(client, sid)["status"] == "done" and last(client, sid)["looked"] == []
    # A PC's answer could carry the code into that same chat, so it gets nothing either.
    planner(client, PC)
    generate(client, sid), plan_step(app)
    own = Runner("ok")
    work(app, tmp_path, own)
    assert RULES not in own.prompts[0] and "You may look into the repo" not in own.prompts[0]


def test_looks_end_after_a_few_rounds_and_without_a_pc(env, tmp_path, repo):
    app, client, cloud = env
    worker_on(client)
    sid = planned(app, client, tmp_path, {"provider_id": provider(client)}, allow_cloud_review=True)
    cloud.script = [ASK] * 9
    generate(client, sid)
    for _ in range(repo_looks.ROUNDS):
        plan_step(app)
        work(app, tmp_path, Runner())
    plan_step(app)
    assert last(client, sid)["status"] == "done" and "You cannot look up anything more" in cloud.prompt(-1)
    generate(client, sid), plan_step(app)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE repo_looks SET created_at = 1 WHERE status = 'pending'")
    cloud.script = ["Without it, then."]
    plan_step(app)
    assert last(client, sid)["content"] == "Without it, then." and "No PC with this repo was free" in cloud.prompt(-1)


def test_an_older_worker_is_never_given_a_look(env, tmp_path, repo):
    app, client, cloud = env
    worker_on(client, repo_look=False)
    sid = planned(app, client, tmp_path, {"provider_id": provider(client)}, allow_cloud_review=True)
    cloud.script = ["ok"]
    generate(client, sid), plan_step(app)
    assert "You may look into the repo" not in cloud.prompt(0)


def test_looks_read_one_commit_and_leave_secrets_out(tmp_path, repo):
    tree = planning_looks.open_tree(tmp_path / "repos", "demo", "main")
    assert ".env" not in tree.files and "server.pem" not in tree.files and "calc.py" in tree.files
    assert "hunter2" not in tree.search("hunter2") and "calc.py:1" in tree.search("DEF ADD")
    assert tree.search("(") != "Nothing found."  # Plain text, not a pattern.
    assert tree.search("--output=x") == "Nothing found." and not list(tmp_path.rglob("x"))
    from coordinator.models import LookJob
    said = planning_looks.look(tmp_path / "repos", LookJob(root_path="demo", ref="main", requests=[
        ("READ", ".env"), ("READ", "../demo/calc.py"), ("LIST", "tests")]))
    assert "hunter2" not in said and said.count("no such file") == 2 and "test_calc.py" in said


@pytest.mark.parametrize("text, count", [
    (ASK, 2), (ASK + "\n" + ASK, 2), ("\n".join(f"=== READ: f{i} ===" for i in range(9)), 5), ("Just words.", 0),
    ('{"parts": [], "summary": "=== READ: a ==="}', 0), ("=== READ: a ===\n" + '{"parts": []}', 0)])
def test_request_lines(text, count):
    assert len(repo_looks.wanted(text)) == count


# --- AGENTS.md ----------------------------------------------------------------

def test_developer_and_reviewer_are_told_the_rules(env, tmp_path, repo):
    app, client, _ = env
    enable(client, roles=("developer", "tester", "contrarian"))
    run_id = repo_run(client, register(client))
    developer, reader = Runner(GOOD), Runner("VERDICT: PASS")
    work(app, tmp_path, developer), work(app, tmp_path, reader)
    assert RULES in developer.prompts[0] and RULES in reader.prompts[0]
    assert detail(client, run_id)["tasks"][0]["status"] == "done"


def test_rules_are_bounded_and_say_so():
    assert project_rules.clip("a\n") == "a" and project_rules.section("") == ""
    long = project_rules.clip("x" * 9000)
    assert len(long) < project_rules.LIMIT + 200 and "was cut here" in long


# --- questions ----------------------------------------------------------------

def test_a_planner_suggests_answers_and_one_press_takes_them(env):
    app, client, cloud = env
    planner(client, {"provider_id": provider(client)})
    sid = session(client, plan=None)
    cloud.script = [json.dumps({"summary": "s", "parts": [{"id": "a", "goal": "g"}, {"id": "b", "goal": "h"}], "open_questions": [
        {"question": "Which\nformat?", "suggested": "CSV"}, {"question": "Who?"}, "When?"]})]
    generate(client, sid, "draft"), plan_step(app)
    draft = get(client, f"/schematics/{sid}")["draft"]["draft"]
    assert draft["open_questions"] == ["Which format?", "Who?", "When?"] and draft["suggested_answers"] == {"Which format?": "CSV"}
    nothing, taken, why, full = js("plan-draft.js", f"""(() => {{ const p = {json.dumps(draft)}, full = structuredClone(p);
      full.parts[1].invariants = Array(20).fill('x'); const why = M.take(full, ['Which format?']);
      return [M.take(p, ['Which format?']), p, why, full]; }})()""")
    assert nothing == "" and taken["open_questions"] == ["Who?", "When?"] and taken["suggested_answers"] == {}
    assert all(p["invariants"] == ["Decided: Which format? CSV"] for p in taken["parts"])
    assert "still open" in why and len(full["open_questions"]) == 3 and full["parts"][0]["invariants"] == []
    call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 1, "draft": taken}, 200)
