"""Guards around planning and approval: -cloud models, prompt size, request slots, plan digest, overlaps."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import DASH
from test_cloud_routing import add, env, get, provider, run, step  # noqa: F401 (env is a fixture)
from test_fanout import new_run, node, submit, tasks
from test_schematic_local import PC, claim, pc_on
from test_schematics import PLAN, call, generate, last, plan_step, planner, session
from test_swarm_loop import FakeRunner, work

from coordinator import limits, prompt_budget, scope_overlap
from coordinator.loop_schema import SubLoop
from coordinator.prompt_budget import PromptTooLarge, fit
from worker_node.config import WorkerSettings

CLOUDY = "gpt-oss:120b-cloud"
CHECKS = {"checks": [{"name": "pytest"}]}
ROOT = Path(__file__).parents[1]


def repo(client, name="r", **extra):
    return call(client, "POST", "/repos", {"name": name, "root_path": name, **extra}, 201)["repo_id"]


# --- Ollama's own cloud -------------------------------------------------------

def test_no_role_may_use_an_ollama_cloud_model(env):
    _, client, _ = env
    entry = [{"provider_id": "ollama", "model": CLOUDY}]
    for extra in ({"role_models": {"developer": entry}}, {"role_models": {"tester": entry}},
                  {"role_routing": {"tester": {"preferred_backend": "ollama", "model": CLOUDY}}},
                  {"spec": {"model": CLOUDY}}):
        reply = client.post("/runs", json={"topic": "t", **extra}, headers=DASH)
        assert reply.status_code == 422 and "not on the PC" in reply.text, extra
    assert add(client, run(client)["run_id"], payload={"prompt": "p", "model": "kimi-k2:cloud"}).status_code == 422
    assert client.patch("/config", json={"role_models": {"tester": entry}}, headers=DASH).status_code == 422
    assert get(client, "/runs?limit=50") and all(r["topic"] == "r" for r in get(client, "/runs?limit=50"))


def test_the_worker_refuses_its_own_cloud_default(env, tmp_path, monkeypatch):
    app, client, _ = env
    node(client)
    task_id = add(client, run(client, max_retries=0)["run_id"]).json()["task_id"]
    runner = FakeRunner("x")
    runner.generate = lambda *a: pytest.fail("the prompt was sent")
    monkeypatch.setattr(WorkerSettings.model_fields["default_model"], "default", CLOUDY)
    WorkerSettings.model_rebuild(force=True)
    try:
        work(app, tmp_path, runner=runner)
    finally:
        monkeypatch.undo()
        WorkerSettings.model_rebuild(force=True)
    assert get(client, f"/tasks/{task_id}")["status"] == "failed"


# --- prompt size --------------------------------------------------------------

def test_only_old_chat_is_ever_cut():
    chat = "old " * 1000 + "newest"
    got, dropped = fit("RULES", chat, "ASK", 2000)
    assert got == "RULES" + prompt_budget.CUT + chat[dropped:] + "ASK"
    assert len(got) == 2000 and got.startswith("RULES" + prompt_budget.CUT) and got.endswith("newestASK")
    assert fit("a", "short", "b", 100) == ("ashortb", 0)
    assert len(fit("a", chat, "b", 100_000, chat_limit=1500)[0]) == 1502
    assert fit("a" * 95, "", "b", 100)[0] == "a" * 95 + "b"  # No chat needs no room.
    for before in ("a" * 1500, "a" * 5000):
        with pytest.raises(PromptTooLarge, match="limit is 2000"):
            fit(before, chat, "", 2000)


def test_a_plan_too_large_for_the_pc_moves_on(env):
    app, client, cloud = env
    pc_on(client)
    pid = provider(client)
    planner(client, PC, {"provider_id": pid})
    parts = [{"id": f"p{i}", "goal": "g" * 400, "files": [f"src/{i}/{'m' * 60}{j}.py" for j in range(20)]}
             for i in range(20)]
    sid = session(client, {"parts": parts})
    generate(client, sid), plan_step(app)
    found = last(client, sid)
    assert (found["status"], found["provider_id"]) == ("done", pid) and claim(client)["task"] is None
    assert "too large" in found["fallbacks"][0]["reason"] and parts[19]["files"][19] in cloud.prompt(0)
    planner(client, PC)  # With nothing else in the list the reply fails; it never hangs.
    generate(client, sid), plan_step(app)
    assert last(client, sid)["status"] == "failed" and "too large" in last(client, sid)["reason"]


def test_the_pc_prompt_keeps_the_plan_and_the_newest_message(env):
    app, client, _ = env
    pc_on(client)
    planner(client, PC)
    sid = session(client)
    for text in ("FIRST " + "x" * 4000, "y" * 4000, "LAST words"):
        call(client, "POST", f"/schematics/{sid}/messages", {"content": text}, 201)
    generate(client, sid), plan_step(app)
    prompt = claim(client)["task"]["payload"]["prompt"]
    assert len(prompt) <= prompt_budget.LOCAL_LIMIT and "FIRST" not in prompt
    assert "LAST words" in prompt and "app/export.py" in prompt and "You help plan" in prompt


# --- request slots ------------------------------------------------------------

def test_two_callers_never_share_the_last_slot():
    limiter, row = limits.ProviderLimits(), {"provider_id": "p", "kind": "groq", "rpm": 5}
    with ThreadPoolExecutor(16) as pool:
        assert sum(pool.map(lambda _: limiter.reserve(row), range(200))) == 5
    assert limiter.opens_at("p") > 0
    limiter = limits.ProviderLimits()
    limiter.rate_limited("p", 60, now=100)
    assert not limiter.reserve(row, now=159) and limiter.reserve(row, now=161)


def taken_meanwhile(app, monkeypatch):
    """The slot is free when the task is claimed and gone when the request is made."""
    monkeypatch.setattr(app.state.limits, "skip", lambda conn, now=None: [])


def test_losing_the_slot_costs_the_task_nothing(env, monkeypatch):
    app, client, cloud = env
    pid = provider(client)
    client.patch(f"/providers/{pid}", json={"rpm": 1}, headers=DASH)
    run_id = run(client, provider_id=pid, max_retries=0)["run_id"]
    first, second = (add(client, run_id).json()["task_id"] for _ in range(2))
    taken_meanwhile(app, monkeypatch)
    assert step(app) and step(app) and len(cloud.requests) == 1
    assert get(client, f"/tasks/{first}")["status"] == "done"
    with app.state.db.transaction() as conn:
        row = dict(conn.execute("SELECT * FROM tasks WHERE task_id = ?", (second,)).fetchone())
    assert (row["status"], row["failures"], row["outages"]) == ("queued", 0, 0) and row["not_before"] > 0
    assert step(app) is False  # Not probed again until the window opens.


def test_a_retry_without_a_slot_still_counts_as_an_outage(env):
    app, client, cloud = env
    pid = provider(client)
    client.patch(f"/providers/{pid}", json={"rpm": 1}, headers=DASH)
    task_id = add(client, run(client, provider_id=pid)["run_id"]).json()["task_id"]
    cloud.script = [503, "never asked"]
    assert step(app) and len(cloud.requests) == 1
    with app.state.db.transaction() as conn:
        assert conn.execute("SELECT outages FROM tasks WHERE task_id = ?", (task_id,)).fetchone()[0] == 1


# --- approval -----------------------------------------------------------------

def test_an_approval_is_only_for_the_plan_that_was_shown(env):
    _, client, _ = env
    run_id = new_run(client)
    path = f"/runs/{run_id}/loop-schema"
    assert get(client, path) == {"run_id": run_id, "status": "none", "schema": None, "digest": None,
                                 "repo": None, "models": {}, "new_files": {}, "take_turns": [], "combine": "", "proofs": {}, "warnings": []}
    submit(client, run_id)
    shown = get(client, path)["digest"]
    assert get(client, path)["digest"] == shown
    call(client, "POST", f"{path}/reject", {}, 200)
    submit(client, run_id, {"run_id": run_id, "sub_loops": [{"sub_loop_id": "api", "goal": "Something else"}]})
    refused = call(client, "POST", f"{path}/approve", {"digest": shown}, 409)
    assert "changed after it was shown" in refused["detail"] and tasks(client, run_id) == []
    assert [i["trigger"] for i in get(client, "/action-items")] == ["schema_needs_approval"]
    call(client, "POST", f"{path}/approve", {"digest": "short"}, 422)
    call(client, "POST", f"{path}/approve", {"digest": get(client, path)["digest"]}, 200)
    assert len(tasks(client, run_id)) == 1
    other = new_run(client)
    submit(client, other)
    call(client, "POST", f"/runs/{other}/loop-schema/approve", None, 200)  # Older dashboards send no body.


def test_the_card_facts_name_the_repo_checks_and_models_in_order(env):
    _, client, _ = env
    pid = provider(client, label="Groq")
    rid = repo(client, allow_cloud_review=True)
    run_id = new_run(client, repo_id=rid, stop_hook_policy=CHECKS, base_ref="dev", preferred_backend=None,
                     role_models={"tester": [{"provider_id": pid, "model": "a"}, {"provider_id": "ollama"}]})
    own = {"developer": [{"provider_id": "ollama", "model": "qwen3:8b"}]}
    subs = [{"sub_loop_id": "a", "goal": "g", "brief": {"files": ["a.py"]}, "role_models": own},
            {"sub_loop_id": "b", "goal": "g", "roles": ["developer"], "depends_on": ["a"]}]
    assert submit(client, run_id, {"run_id": run_id, "sub_loops": subs}).status_code == 201
    found = get(client, f"/runs/{run_id}/loop-schema")
    assert found["repo"] == {"name": "r", "base_ref": "dev", "allow_test_edits": False, "tools": [],
                             "checks": [{"name": "pytest", "required": True}]}
    assert found["models"]["a"] == {
        "developer": ["ollama on the PC: qwen3:8b"], "tester": ["Groq: a", "ollama on the PC: default model"],
        "contrarian": ["ollama on the PC: default model"]}
    assert found["warnings"] == ["b has no file list, so it may change any file in the repo"]


def test_the_card_text():
    code = """const A = require(process.argv[1]);
    const held = JSON.parse(process.argv[2]), item = {action_id: "a", trigger: "schema_needs_approval", run_id: "r"};
    const doc = {createElement: (tag) => ({children: [], appendChild(c) { this.children.push(c); }, replaceChildren() {},
      set innerHTML(v) { throw new Error("innerHTML"); }})};
    const host = doc.createElement("div"); let sent;
    A.renderNeeds(doc, host, [A.itemModel(item, held)], {approve: (m) => { sent = m.plan.digest; }});
    const text = (n) => [n.textContent, ...n.children.flatMap(text)].filter(Boolean);
    const find = (n) => n.textContent === "Approve" ? n : n.children.map(find).find(Boolean);
    find(host).onclick(); console.log(JSON.stringify([text(host), sent]));"""
    sub = {"sub_loop_id": "a", "goal": "<b>g</b>", "roles": ["developer"], "brief": {"files": ["a.py"]}}
    held = {"status": "pending", "digest": "d1", "schema": {"sub_loops": [sub, {**sub, "sub_loop_id": "b", "brief": None}]},
            "repo": {"name": "r", "base_ref": "main", "checks": [{"name": "pytest", "required": True}]},
            "models": {"a": {"developer": ["PC: x", "Groq: y"]}}, "warnings": ["w"]}

    def show(body):
        done = subprocess.run(["node", "-e", code, str(ROOT / "dashboard" / "approvals.js"), json.dumps(body)],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    text, sent = show(held)
    assert sent == "d1" and {"May change only: a.py", "May change any file", "Warning: w", "a: <b>g</b>  [developer]",
                             "developer uses PC: x, then Groq: y", "Repo r, starting from main"} <= set(text)
    assert any("pytest" in t and "code a model wrote" in t for t in text)
    text, sent = show({"status": "pending", "schema": held["schema"]})  # An older coordinator.
    assert sent is None and any("does not report" in t for t in text)


# --- overlapping files --------------------------------------------------------

def loop(name, files=(), after=()):
    return SubLoop(sub_loop_id=name, goal="g", depends_on=list(after), brief={"files": list(files)} if files else None)


def test_which_parts_overlap():
    clash = scope_overlap.conflict
    assert "a and b" in clash([loop("a", ["x.py"]), loop("b", ["X.py"])])  # One file on Windows.
    assert clash([loop("a", ["x.py"]), loop("b", ["y.py"])]) is None
    chain = [loop("a", ["x.py"]), loop("b", ["y.py"], ["a"]), loop("c", ["x.py"], ["b"])]
    assert clash(chain) is None  # c follows a, through b.
    assert "c and d" in clash([loop("a"), loop("c", ["x.py"], ["a"]), loop("d", ["x.py"], ["a"])])


def test_overlaps_are_refused_in_repo_plans_only(env):
    _, client, _ = env
    parts = [{"id": i, "goal": "g", "files": ["same.py"]} for i in "ab"]
    sid = session(client, {"parts": parts}, repo_id=repo(client))
    assert "side by side" in call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 409)["detail"]
    subs = [{"sub_loop_id": i, "goal": "g", "brief": {"files": ["same.py"]}} for i in "ab"]
    bound = new_run(client, repo_id=repo(client, "other"), stop_hook_policy=CHECKS)
    assert submit(client, bound, {"run_id": bound, "sub_loops": subs}).status_code == 409
    plain = new_run(client)
    assert submit(client, plain, {"run_id": plain, "sub_loops": subs}).status_code == 201
    call(client, "POST", f"/schematics/{session(client, {'parts': parts})}/freeze", {"version": 1}, 200)
    sid = session(client, PLAN, repo_id=repo(client, "third"))
    frozen = call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    assert frozen["warnings"] == ["docs has no file list, so it may change any file in the repo"]
