"""Plans about several repos: real file names, privacy, model suggestions and one run per repo."""
import asyncio
import json
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from conftest import DASH, WORKER
from repo_helpers import make_repo, register, sh
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_tab import js
from test_schematic_local import PC, claim, pc_on
from test_schematics import call, counts, generate, last, plan_step, planner, session

from coordinator import repo_listing, schematic_prompt
from worker_node.client import CoordinatorClient
from worker_node.config import WorkerSettings
from worker_node.executor import Executor
from worker_node.jobs import Jobs

NEW_WORKER = {"repo_listing": True, "local_models": ["qwen3:8b", "gpt-oss:120b-cloud", "nomic-embed-text"]}


def worker_on(client, roles=("planner", "developer"), hardware=NEW_WORKER):
    client.post("/nodes/register", json={"node_id": "pc", "hardware": hardware}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    client.patch("/nodes/pc/roles", json={"roles": list(roles)}, headers=DASH)


def work(app, tmp_path):
    """The real worker takes one task. No model may be asked."""
    class Runner:
        async def generate(self, *_):
            raise AssertionError("a listing asked a model")

    async def go():
        api = CoordinatorClient("http://test", "test-worker", "pc")
        await api.aclose()
        api._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=WORKER)
        jobs = Jobs(60)
        jobs.compute_enabled = True
        executor = Executor(api, jobs, Runner(), WorkerSettings(
            coordinator_url="http://test", worker_auth_token="test-worker", node_id="pc",
            output_dir=tmp_path / "out", repos_root=tmp_path / "repos", allow_checks=True))
        held = await api.claim(executor.repo_names())
        if held.task:
            job = jobs.add(held.lease.lease_id, held.task.task_id, time.monotonic())
            await executor.run(job, held.task, held.review_input, held.repo, held.schematic_reply, held.listing)
        await api.aclose()
        return held
    return asyncio.run(go())


def read_names(app, client, tmp_path, sid, repo_id):
    call(client, "POST", f"/schematics/{sid}/sources/{repo_id}/listing", {}, 202)
    work(app, tmp_path)
    return next(s for s in get(client, f"/schematics/{sid}")["sources"] if s["repo_id"] == repo_id)


def store(app, repo_id, paths, ref="main", total=None):
    with app.state.db.transaction() as conn:
        task = conn.execute("SELECT task_id FROM tasks LIMIT 1").fetchone()
        if task is None:
            repo_listing.request(conn, repo_id, ref)
            conn.execute("DELETE FROM repo_listings")
            task = conn.execute("SELECT task_id FROM tasks LIMIT 1").fetchone()
        conn.execute("INSERT INTO repo_listings (repo_id, ref, status, sha, paths, total, task_id, created_at, finished_at) "
                     "VALUES (?, ?, 'done', ?, ?, ?, ?, 1, 1)", (repo_id, ref, "a" * 40, json.dumps(paths), total or len(paths), task[0]))
        conn.execute("UPDATE tasks SET status = 'done'")


# --- file names ---------------------------------------------------------------

def test_a_worker_reads_names_and_wrong_paths_show(env, tmp_path):
    app, client, _ = env
    worker_on(client)
    path, rid = make_repo(tmp_path / "repos"), register(client)
    parts = [{"id": "a", "goal": "g", "files": ["calc.py", "clac.py"]}]
    sid = session(client, {"parts": parts}, repo_id=rid)
    assert get(client, f"/schematics/{sid}")["file_marks"] == {"a": {"calc.py": "unknown", "clac.py": "unknown"}}
    source = read_names(app, client, tmp_path, sid, rid)
    head = sh(path, "rev-parse", "HEAD")
    assert (source["listing"]["status"], source["listing"]["sha"], source["listing"]["total"]) == ("done", head, 2)
    assert "paths" not in source["listing"] and counts(app)[2] == 0
    assert get(client, f"/schematics/{sid}")["file_marks"] == {"a": {"calc.py": "exists", "clac.py": "new"}}
    call(client, "PATCH", "/config", {"default_checks": ["pytest"]}, 200)
    sh(path, "commit", "-q", "--allow-empty", "-m", "a fix")  # After the names were read.
    head = sh(path, "rev-parse", "HEAD")
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    work(app, tmp_path)  # The freeze asked for the newest commit by itself.
    sh(path, "commit", "-q", "--allow-empty", "-m", "later")  # The branch moves; the plan does not.
    run_id = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)["run_id"]
    card = get(client, f"/runs/{run_id}/loop-schema")
    assert card["repo"]["base_ref"] == head and card["new_files"] == {"a": ["clac.py"]}


@pytest.mark.parametrize("read_before_an_hour_passed", [False, True])
def test_an_old_reading_never_pins_the_run(env, tmp_path, read_before_an_hour_passed):
    app, client, _ = env
    worker_on(client)
    make_repo(tmp_path / "repos")
    rid = register(client)
    sid = session(client, {"parts": [{"id": "a", "goal": "g", "checks": ["pytest"]}]}, repo_id=rid)
    work(app, tmp_path)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    if read_before_an_hour_passed:
        work(app, tmp_path)
        with app.state.db.transaction() as conn:
            conn.execute("UPDATE repo_listings SET finished_at = finished_at - 3600")
            conn.execute("UPDATE schematic_sessions SET updated_at = updated_at - 7200")
    run_id = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)["run_id"]
    assert get(client, f"/runs/{run_id}")["base_ref"] is None  # The PC looks up the branch when it starts.


def test_a_bad_branch_fails_and_can_be_asked_again(env, tmp_path):
    app, client, _ = env
    worker_on(client)
    make_repo(tmp_path / "repos")
    rid = register(client)
    sid = session(client, plan=None, repo_id=rid)
    call(client, "PATCH", f"/schematics/{sid}/sources/{rid}", {"base_ref": "nope"}, 200)
    work(app, tmp_path)  # Adding the repo already asked for main.
    assert "nope is not in this repo" in read_names(app, client, tmp_path, sid, rid)["listing"]["reason"]
    call(client, "PATCH", f"/schematics/{sid}/sources/{rid}", {"base_ref": None}, 200)
    assert read_names(app, client, tmp_path, sid, rid)["listing"]["status"] == "done"


def test_only_a_worker_that_can_list_gets_the_task(env):
    app, client, _ = env
    pc_on(client)  # An older worker: its profile says nothing about listing.
    rid = register(client)
    sid = session(client, plan=None, repo_id=rid)
    for _ in range(2):  # Asking twice makes one task.
        call(client, "POST", f"/schematics/{sid}/sources/{rid}/listing", {}, 202)
    body = {"node_id": "pc", "repos": ["demo"]}
    assert counts(app)[1] == 1 and client.post("/tasks/claim", json=body, headers=WORKER).json()["task"] is None
    worker_on(client)
    assert claim(client)["task"] is None  # It does not have the folder.
    held = client.post("/tasks/claim", json=body, headers=WORKER).json()
    assert held["listing"] == {"root_path": "demo", "ref": "main", "rules": True} and held["repo"] is None
    path = f"/tasks/{held['task']['task_id']}/listing"
    report = {"node_id": "pc", "lease_id": "other", "sha": "a" * 40, "paths": ["a.py", "../x", ".git/config"], "total": 3}
    assert client.post(path, json=report, headers=WORKER).status_code == 409  # Needs the live lease.
    assert client.post(path, json=report, headers=DASH).status_code == 403
    assert client.post(path, json={**report, "lease_id": held["lease"]["lease_id"]}, headers=WORKER).status_code == 200
    with app.state.db.transaction() as conn:
        found = repo_listing.names(conn, rid, "main")
    assert found["paths"] == ["a.py"] and not found["complete"] and repo_listing.mark(found, "b.py") == "unknown"


def test_names_fill_only_spare_room(env):
    app, client, _ = env
    rid = register(client)
    names = [f"pkg/deep/module_{i:03}.py" for i in range(400)]
    store(app, rid, names)
    sid = session(client, plan=None, repo_id=rid)
    call(client, "POST", f"/schematics/{sid}/messages", {"content": "Change module_399.py. " + "x" * 5000}, 201)
    message = {"session_id": sid, "message_id": 0, "mode": "chat", "base_version": 0}
    with app.state.db.transaction() as conn:
        prompt = schematic_prompt.build(conn, message, {}, 8000)
        tight = schematic_prompt.build(conn, message, {}, 1360)
    assert len(prompt) <= 8000 and "module_399.py\npkg" in prompt and "more)" in prompt  # The one named comes first.
    assert "Files in demo" not in tight and tight.count("x") > 500


# --- privacy ------------------------------------------------------------------

def test_one_private_repo_keeps_the_whole_chat_on_the_pc(env):
    app, client, cloud = env
    planner(client, {"provider_id": provider(client)})
    shared, secret = register(client, "shared", allow_cloud_review=True), register(client, "secret")
    sid = session(client, plan=None, repo_id=shared, allow_cloud=True)
    generate(client, sid), plan_step(app)
    assert len(cloud.requests) == 1
    call(client, "POST", f"/schematics/{sid}/sources", {"repo_id": secret}, 201)  # The first consent does not cover it.
    assert "secret does not allow" in generate(client, sid, code=422)["detail"] and len(cloud.requests) == 1
    call(client, "POST", f"/schematics/{sid}/sources", {"repo_id": secret, "allow_cloud": True}, 409)
    assert client.delete(f"/schematics/{sid}/sources/{secret}", headers=DASH).status_code == 405
    assert client.delete(f"/repos/{secret}", headers=DASH).status_code == 409


# --- model suggestions --------------------------------------------------------

def test_suggestions_come_only_from_models_that_are_allowed(env):
    app, client, cloud = env
    worker_on(client)
    groq = provider(client, label="G")
    off = provider(client, label="off", kind="openrouter", default_model="paid/model")
    call(client, "PATCH", f"/providers/{off}", {"enabled": False}, 200)
    provider(client, label="paid", kind="openrouter", default_model="paid/other")
    planner(client, {"provider_id": groq})
    rid = register(client, allow_cloud_review=True)
    sid = session(client, plan=None, repo_id=rid)
    part = {"id": "a", "goal": "g", "role_models": {"developer": [{"provider_id": groq}]}, "models": {
        "developer": "m1", "tester": "m2", "contrarian": "m9", "planner": "m1"}}
    cloud.script = [json.dumps({"parts": [part, {"id": "b", "goal": "g", "models": {"developer": "m2"}}, {"id": "c", "goal": "g", "models": "m1"}]})]
    generate(client, sid, "draft"), plan_step(app)
    prompt = cloud.prompt(0)
    assert "m1 = qwen3:8b (on the PC): developer, tester, contrarian" in prompt
    assert "m2 = llama-3.1-8b (cloud): tester, contrarian" in prompt  # Repo work never runs in the cloud.
    assert "m3" not in prompt and all(x not in prompt for x in ("-cloud", "paid/", "embed"))
    found = get(client, f"/schematics/{sid}")
    assert last(client, sid)["suggestions"] == {"a": {
        "developer": {"provider_id": "ollama", "model": "qwen3:8b", "tokens_per_sec": None},
        "tester": {"provider_id": groq, "model": "llama-3.1-8b", "tokens_per_sec": None}}}
    assert found["draft"]["draft"]["parts"][0]["role_models"] == {}  # Nothing is applied by itself.


# --- one run per repo ---------------------------------------------------------

def two(client, **parts):
    ids = [register(client, name) for name in ("api", "web")]
    draft = {"parts": [{"id": "a", "goal": "g", "source": "api", "files": ["same.py"], "checks": ["pytest"], **parts.get("a", {})},
                       {"id": "b", "goal": "g", "source": "web", "files": ["same.py"], "checks": ["ruff"], **parts.get("b", {})}]}
    sid = session(client, draft, repo_id=ids[0])
    call(client, "POST", f"/schematics/{sid}/sources", {"repo_id": ids[1], "base_ref": "dev"}, 201)
    return sid, ids


@pytest.mark.parametrize("change, words", [
    ({"source": None}, "does not say which repo"), ({"source": "other"}, "which this plan does not have"),
    ({"depends_on": ["a"]}, "part in another repo"), ({"source": "api"}, "side by side")])
def test_parts_must_fit_their_repos(env, change, words):
    _, client, _ = env
    sid, _ = two(client, b=change)
    assert words in call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 409)["detail"]


def test_each_repo_gets_its_own_run_and_a_repeat_makes_only_what_is_missing(env, monkeypatch):
    app, client, _ = env
    sid, ids = two(client)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    call(client, "PATCH", "/config", {"allowed_checks": ["pytest"]}, 200)  # The second run is refused.
    assert "ruff" in call(client, "POST", f"/schematics/{sid}/hand-off", {}, 422)["detail"]
    half = get(client, f"/schematics/{sid}")
    assert half["status"] == "frozen" and [bool(s["run_id"]) for s in half["sources"]] == [True, False]
    assert "reject every run" in call(client, "POST", f"/schematics/{sid}/reopen", None, 409)["detail"]
    call(client, "PATCH", "/config", {"allowed_checks": ["pytest", "ruff"]}, 200)
    done = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)
    runs = [s["run_id"] for s in done["sources"]]
    assert counts(app) == (2, 2, 0) and runs[0] == half["sources"][0]["run_id"] == done["run_id"]
    first, second = (get(client, f"/runs/{r}") for r in runs)
    assert (first["topic"], second["topic"]) == ("CSV export (api)", "CSV export (web)")
    assert (first["repo_id"], second["repo_id"], second["base_ref"]) == (*ids, "dev")
    assert [c["name"] for c in second["stop_hook_policy"]["checks"]] == ["ruff"]
    call(client, "POST", f"/runs/{runs[0]}/loop-schema/approve", None, 200)
    assert [t["payload"]["sub_loop_id"] for t in get(client, f"/runs/{runs[0]}")["tasks"]] == ["a"]
    assert get(client, f"/runs/{runs[1]}")["tasks"] == []  # Its own approval is still open.
    call(client, "POST", f"/runs/{runs[1]}/loop-schema/reject", {}, 200)
    call(client, "POST", f"/schematics/{sid}/reopen", None, 409)  # One repo is already at work.


def test_the_page_explains_a_listing():
    source = {"name": "api", "base_ref": None, "default_branch": "main"}
    done = {"status": "done", "sha": "abcdef1234567890", "total": 7, "complete": True, "finished_at": 0}
    say = js("plan-sources.js", f"{json.dumps([None, {'status': 'pending'}, {'status': 'failed', 'reason': 'x'}, done])}"
             f".map((listing) => M.listingText({{...{json.dumps(source)}, listing}}, 3 * 86400000)[0])")
    assert "not read yet" in say[0] and "WORKER_ALLOW_CHECKS=1" in say[1] and say[2].endswith(": x")
    assert say[3] == "Starts from the newest commit of main, read again when you check the plan. Last read 3 days ago: abcdef1234, 7 files."
    assert js("plan-sources.js", 'M.markLines({"a.py": "new", "b.py": "exists", "c.py": "unknown"})') == [
        "New files, not in the repo now: a.py", "Not checked against the repo: c.py"]
