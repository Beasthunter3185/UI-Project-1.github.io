"""Rules that could be removed without any other test noticing (found by breaking the code on purpose, `scripts/try_the_tests.py`).
Each test shows the damage the rule prevents, not that a line exists."""
import asyncio
import hashlib
import socket
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from conftest import DASH, WORKER
from repo_helpers import make_repo
from test_accept_review import accept, blocked_by_tester, read
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_sources import two
from test_schematics import call

from coordinator.checkup import Status
from coordinator.setup_check import check_run
from coordinator.voice_talk import Talk
from publisher.__main__ import Publisher
from worker_node import desk_trees, listing, load, planning_looks, review
from worker_node.client import CoordinatorClient, CoordinatorError
from worker_node.gitops import GitError
from worker_node.paths import UnsafePath


RESULT = {"task_id": "x", "topic": "t", "model": "m", "prompt": "p", "response": "secret", "completed_at": 1.0}


def test_a_changed_file_is_refused_by_the_pc():
    """The reviewer would otherwise judge something the developer never wrote."""
    async def fetch(sent: bytes, status=200):
        client = CoordinatorClient("http://test", "t", "pc")
        await client.aclose()
        client._http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(lambda r: httpx.Response(status, content=sent)))
        try:
            return await client.download("run", "file", "task", "lease", hashlib.sha256(b"the work").hexdigest())
        finally:
            await client.aclose()

    assert asyncio.run(fetch(b"the work")) == b"the work"
    with pytest.raises(CoordinatorError, match="SHA-256"):
        asyncio.run(fetch(b"other work"))
    with pytest.raises(CoordinatorError):
        asyncio.run(fetch(b"the work", status=500))


@pytest.mark.parametrize("change", ["UPDATE tasks SET attempt = attempt + 1 WHERE role = 'tester'", "UPDATE tasks SET status = 'queued' WHERE role = 'developer'",
                                    "UPDATE tasks SET verdict = 'FAIL' WHERE role = 'developer'"])
def test_an_old_no_of_the_reviewer_cannot_be_overruled_for_newer_work(env, tmp_path, change):  # noqa: F811
    app, client, run_id = blocked_by_tester(env, tmp_path)
    seen = read(client, f"/runs/{run_id}")["blocked_reviews"][0]
    with app.state.db.transaction() as conn:
        conn.execute(change)
        now = conn.execute("SELECT attempt FROM tasks WHERE role = 'tester'").fetchone()["attempt"]
    assert accept(client, run_id, {**seen, "attempt": now}).status_code == 409
    assert read(client, f"/runs/{run_id}")["blocked_reviews"] == []


def test_no_work_starts_outside_the_pcs_hours():
    settings = SimpleNamespace(hours="22-7", pause_on_battery=False, yield_gpu=False)
    at = lambda hour: load.waiting(None, settings, None, datetime(2026, 1, 1, hour, 30))  # noqa: E731
    assert "outside its hours (22-7)" in at(12) and "outside" in at(7) and at(23) is None and at(6) is None


@pytest.mark.parametrize("ask", [lambda root, name, ref: listing.read(root, SimpleNamespace(root_path=name, ref=ref)), planning_looks.open_tree])
def test_only_repos_and_only_known_commits_are_read(tmp_path, ask):
    make_repo(tmp_path / "repos")
    (tmp_path / "repos" / "private notes").mkdir()
    (tmp_path / "repos" / "private notes" / "a.txt").write_text("x")
    ask(tmp_path / "repos", "demo", "main")
    for name in ("private notes", "..", "gone"):
        with pytest.raises(UnsafePath, match="no repository named"):
            ask(tmp_path / "repos", name, "main")
    with pytest.raises(GitError, match="not in this repo"):
        ask(tmp_path / "repos", "demo", "no-such-branch")


def test_a_task_id_is_never_used_as_a_path(tmp_path):
    (tmp_path / "out").mkdir()
    text = review.TaskResult(**RESULT).model_dump_json()
    (tmp_path / "outside.json").write_text(text)
    (tmp_path / "out" / "inside.json").write_text(text)
    assert review._local(tmp_path / "out", "inside") == "secret"
    assert review._local(tmp_path / "out", "../outside") is None


@pytest.mark.parametrize("missing", ["source_branch", "head_sha", "branch"])
def test_an_incomplete_publish_request_pushes_nothing(tmp_path, missing):
    job = {"source_branch": "wip/r/main", "head_sha": "a" * 40, "branch": "agent/x", "root_path": "demo", "open_pr": False, **{missing: None}}
    touched = []
    copy = SimpleNamespace(bring=lambda *a: touched.append("bring"), inspect=lambda *a: 1, push=lambda *a: touched.append("push"))
    with pytest.raises(Exception, match="incomplete"):
        Publisher(tmp_path, "token", None)._publish(SimpleNamespace(**job), copy)
    assert touched == []


def test_a_frozen_plan_keeps_its_repos_and_branches(env):  # noqa: F811
    _, client, _ = env
    sid, ids = two(client)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 200)
    before = get(client, f"/schematics/{sid}")["sources"]
    call(client, "PATCH", f"/schematics/{sid}/sources/{ids[1]}", {"base_ref": "other"}, 409)
    call(client, "POST", f"/schematics/{sid}/sources/{ids[1]}/listing", {}, 409)
    assert "one repo only" in call(client, "POST", f"/schematics/{sid}/hand-off", {"base_ref": "main"}, 422)["detail"]
    assert get(client, f"/schematics/{sid}")["sources"] == before


def test_a_large_file_is_not_read_into_a_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_trees, "MAX_BYTES", 10)
    (tmp_path / "small.txt").write_text("0123456789")
    (tmp_path / "large.txt").write_text("0123456789+")
    tree = desk_trees.FolderTree(tmp_path)
    assert tree.text("small.txt") == "0123456789" and tree.text("large.txt") is None


def test_the_setup_check_speaks_only_of_work_that_waits():
    run = {"topic": "t", "stage": "RUN", "status": "running", "tasks": [{"status": "done", "role": "developer"}]}
    assert not any(c.status == Status.FAIL for c in check_run(run, [], [], {}, []))
    waits = {**run, "tasks": [{"status": "queued", "role": "developer"}]}
    assert any("no PC" in str(c) for c in check_run(waits, [], [], {}, []))
    removed = check_run({**waits, "removed_at": 1}, [], [], {}, [])
    assert len(removed) == 1 and "was removed" in str(removed[0])


def test_the_microphone_ends_with_the_connection():
    """If a phone just disappears, nothing may go on listening."""
    done = []

    class Socket:
        async def receive(self):
            return {"type": "websocket.disconnect"}

    async def go():
        talk = Talk.__new__(Talk)
        async def stop(): done.append("stop")
        async def close(): done.append("live")
        talk.socket, talk.relay = Socket(), SimpleNamespace(talk=talk)
        talk.stop, talk.live, talk._ears = stop, SimpleNamespace(close=close), (None, 1)
        talk._ear = ear = asyncio.create_task(asyncio.sleep(60))
        await talk.run()
        return ear.cancelled(), talk.relay.talk
    assert asyncio.run(go()) == (True, None) and done == ["stop", "live"]


# --- who may have a result ---

def test_only_the_pc_that_did_the_work_may_deliver_it_late(client, app, tmp_path):
    from repo_helpers import enable
    for name in ("pc", "other"):
        enable(client, name)
    run_id = client.post("/runs", json={"topic": "t", "chain_reviews": False}, headers=DASH).json()["run_id"]
    task_id = get(client, f"/runs/{run_id}")["tasks"][0]["task_id"]
    ask = lambda node: client.post(f"/tasks/{task_id}/upload-lease", json={"node_id": node, "sha256": "a" * 64}, headers=WORKER).json()  # noqa: E731
    assert ask("pc")["status"] == "refused"  # Nothing is done yet.
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE tasks SET status = 'done', claimed_by = 'pc'")
    assert ask("other") == {"status": "refused", "lease": None}
    assert ask("pc")["status"] == "granted"


def test_a_pc_reads_only_what_it_reviews(client, app):
    """Being at work on something gives no right to other results."""
    from repo_helpers import enable
    from coordinator import leases, outcomes
    enable(client)
    client.post("/runs", json={"topic": "t", "chain_reviews": False}, headers=DASH)
    held = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    task, lease = held["task"], held["lease"]["lease_id"]
    with app.state.db.transaction() as conn:
        def allowed(payload, parent, run=task["run_id"], wanted="made-it"):
            conn.execute("UPDATE tasks SET payload = ? WHERE task_id = ?", (payload, task["task_id"]))
            conn.execute("PRAGMA defer_foreign_keys = ON")
            conn.execute("UPDATE tasks SET parent_task_id = ? WHERE task_id = ?", (parent, task["task_id"]))
            try:
                outcomes.require_review_of(conn, run, wanted, task["task_id"], "pc", lease)
                return True
            except leases.LeaseError:
                return False
        assert allowed('{"review": true}', "made-it")
        assert not allowed('{}', "made-it") and not allowed('{"review": true}', "another") and not allowed('{"review": true}', "made-it", run="other-run")
        conn.execute("UPDATE tasks SET parent_task_id = NULL")


# --- keys, addresses, sizes ---

@pytest.mark.parametrize("url", ["ftp://example.com", "file://host/etc/passwd", "http://example.com", "https://user:pw@example.com", "https://example.com?key=1"])
def test_keys_go_only_to_plain_https_addresses(url):
    from coordinator.providers import check_url
    with pytest.raises(ValueError):
        check_url(url)


def test_a_huge_request_is_refused_before_it_is_read(tmp_path):
    from signin_helpers import Site
    site = Site(tmp_path)
    try:
        with socket.create_connection(("127.0.0.1", int(site.base.rsplit(":", 1)[1].strip("/"))), timeout=5) as raw:
            raw.sendall(b"POST /api/runs HTTP/1.1\r\nHost: x\r\nContent-Length: 999999999\r\n\r\n")
            assert b" 413 " in raw.recv(200)
    finally:
        site.close()


def test_a_cloud_model_without_a_key_is_passed_over(env):  # noqa: F811
    from coordinator import hierarchy
    app, client, _ = env
    with_key = provider(client)
    choice = {"provider_id": with_key["provider_id"] if isinstance(with_key, dict) else with_key, "model": None}
    with app.state.db.transaction() as conn:
        assert hierarchy._state(conn, "tester", choice, None, ()) == hierarchy.READY
        conn.execute("UPDATE providers SET api_key_enc = ''")
        assert hierarchy._state(conn, "tester", choice, None, ()) is None


# --- the PC ---

def test_the_pc_claims_nothing_while_its_compute_is_off_or_outside_its_hours(tmp_path, monkeypatch):
    from worker_node.agent import Agent
    from worker_node.config import WorkerSettings
    asked = []

    class Model:
        async def list_models(self): return ["m"]
        async def aclose(self): pass

    async def go(on, hours_say):
        agent = Agent(WorkerSettings(coordinator_url="http://test", worker_auth_token="t", node_id="pc", output_dir=tmp_path), Model())
        async def claim(*a, **k):
            asked.append((on, hours_say))
            return SimpleNamespace(task=None, lease=None)
        agent.client.claim = claim
        agent.jobs.compute_enabled = on
        monkeypatch.setattr(load, "waiting", lambda *a: hours_say)
        assert not await agent._claim_and_run()
    for case in ((False, None), (True, "outside its hours"), (True, None)):
        asyncio.run(go(*case))
    assert asked == [(True, None)]


def test_an_app_of_strangers_is_not_started_in_the_owners_account(tmp_path):
    from worker_node import workspace
    settings = SimpleNamespace(apps='{"demo": {"command": "npm start", "port": 3000}}', projects='{"demo": {"where": "apart", "checks": {"test": {"command": "npm test"}}}}')
    started = SimpleNamespace(create=lambda: pytest.fail("a copy was made to start the app"))
    with pytest.raises(workspace.Refused, match="separate Linux box"):
        asyncio.run(workspace._try(settings, started, SimpleNamespace(repo="demo", steps=[], phone=False)))


def test_a_repo_with_a_way_out_of_its_folder_is_not_unpacked(tmp_path, monkeypatch):
    from worker_node import project_files
    make_repo(tmp_path, "demo")
    head = planning_looks.commit_of(tmp_path / "demo", "HEAD")
    real = project_files._entries(tmp_path / "demo", head)
    for path in ("../evil", "a/../../evil", "/etc/evil", "sub/.git/hooks/pre-commit", ".GIT/config"):
        monkeypatch.setattr(project_files, "_entries", lambda *a, p=path: [(real[0][0], real[0][1], p)])
        with pytest.raises(project_files.Unusable, match="unusable path"):
            project_files.read(tmp_path / "demo", head)


def test_a_check_that_takes_too_long_is_not_a_failure_of_the_work(tmp_path, monkeypatch):
    from worker_node import projects
    make_repo(tmp_path, "demo")
    place = projects.Place(tmp_path, "demo", projects.Project(where="here", checks={"test": {"command": "python x"}}))
    asyncio.run(place.install())
    async def endless(*a): return SimpleNamespace(exit_code=None, seconds=600, output="5 passed")
    monkeypatch.setattr(place, "_run", endless)
    found = asyncio.run(place.check("test", planning_looks.commit_of(tmp_path / "demo", "HEAD")))
    assert found.status == "timeout" and "stopped after 10 minutes" in found.output


def test_half_a_sentence_is_not_said_again_in_another_voice():
    from coordinator import voice_relay

    class Voice:
        def __init__(self, name, fails_after): self.name, self.fails_after = name, fails_after
        async def say(self, text):
            for n in range(2):
                if n == self.fails_after:
                    raise voice_relay.StationError("gone")
                yield f"{self.name}{n}"

    async def go(*voices):
        relay = voice_relay.Relay.__new__(voice_relay.Relay)
        relay.parts = lambda kind: list(voices)
        async def allowed(station): return True
        heard = []
        try:
            async for _, piece in relay.say("Hello there.", allowed):
                heard.append(piece)
        except voice_relay.StationError:
            heard.append("nobody")
        return heard
    assert asyncio.run(go(Voice("a", 0), Voice("b", None))) == ["b0", "b1"]  # Nothing was heard: the next PC speaks.
    assert asyncio.run(go(Voice("a", 1), Voice("b", None))) == ["a0"]
    assert asyncio.run(go(Voice("a", 0))) == ["nobody"]


# --- leases, old results, hidden parts ---

def at_work(client, app):
    from repo_helpers import enable
    enable(client)
    run_id = client.post("/runs", json={"topic": "t", "chain_reviews": False}, headers=DASH).json()["run_id"]
    return run_id, client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()


def test_a_late_heartbeat_does_not_bring_a_lease_back(client, app):
    """Another PC may have the task by then: two would write to the same work."""
    run_id, held = at_work(client, app)
    lease = held["lease"]["lease_id"]
    beat = lambda: client.post("/nodes/pc/heartbeat", json={"lease_ids": [lease]}, headers=WORKER).json()  # noqa: E731
    assert beat()["active_lease_ids"] == [lease]
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = 1")
    assert beat()["active_lease_ids"] == [] and get(client, f"/runs/{run_id}")["tasks"][0]["status"] == "queued"


def test_a_finished_task_cannot_be_changed_with_a_lease_to_deliver(client, app):
    _, held = at_work(client, app)
    task_id, lease = held["task"]["task_id"], held["lease"]["lease_id"]
    from coordinator import leases
    with app.state.db.transaction() as conn:
        leases.require_running(conn, task_id, "pc", lease)
        conn.execute("UPDATE tasks SET status = 'done'")
        leases.require_lease(conn, task_id, "pc", lease)  # Delivering is still allowed.
        with pytest.raises(leases.LeaseError, match="not running"):
            leases.require_running(conn, task_id, "pc", lease)


def test_a_result_of_an_earlier_attempt_is_not_what_gets_reviewed(client, app):
    from coordinator import leases, outcomes
    run_id, held = at_work(client, app)
    work, lease = held["task"]["task_id"], held["lease"]["lease_id"]
    headers = {**WORKER, "X-Task-Id": work, "X-Node-Id": "pc", "X-Lease-Id": lease}
    client.post(f"/runs/{run_id}/artifacts", params={"role": "developer", "filename": f"{work}.json"}, content=b'{"response": "old"}', headers=headers)
    with app.state.db.transaction() as conn:
        review = leases.create_task(conn, "look", {"review": True}, run_id=run_id, role="tester", parent_task_id=work)
        assert outcomes.review_input(conn, review).artifact_id
        conn.execute("UPDATE tasks SET claimed_at = claimed_at + 1000 WHERE task_id = ?", (work,))  # Taken again since.
        assert outcomes.review_input(conn, review).artifact_id is None


def test_a_saved_answer_that_was_changed_on_disk_is_not_passed_on(client, app, runs_root):
    from coordinator import handoff_notes
    run_id, held = at_work(client, app)
    work = held["task"]["task_id"]
    headers = {**WORKER, "X-Task-Id": work, "X-Node-Id": "pc", "X-Lease-Id": held["lease"]["lease_id"]}
    client.post(f"/runs/{run_id}/artifacts", params={"role": "developer", "filename": f"{work}.json"}, content=b'{"response": "real"}', headers=headers)
    with app.state.db.transaction() as conn:
        assert handoff_notes.saved(conn, runs_root, run_id, work, "response") == "real"
        path = runs_root / conn.execute("SELECT rel_path FROM artifacts").fetchone()[0]
        path.write_bytes(b'{"response": "fake"}')
        assert handoff_notes.saved(conn, runs_root, run_id, work, "response") is None


def test_the_coordinators_own_node_cannot_be_switched_from_outside(client, app):
    with app.state.db.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO nodes (node_id, hardware, compute_enabled, last_seen) VALUES ('coordinator-cloud', '{}', 1, 1)")
    assert client.post("/nodes/coordinator-cloud/compute", json={"enabled": False}, headers=DASH).status_code == 404
    assert client.post("/nodes/register", json={"node_id": "coordinator-cloud", "hardware": {}}, headers=WORKER).status_code in (404, 422)


def test_a_heartbeat_must_come_before_the_lease_ends(tmp_path):
    from worker_node.config import WorkerSettings
    base = dict(coordinator_url="http://test", worker_auth_token="t", node_id="pc", output_dir=tmp_path, lease_ttl_seconds=60)
    WorkerSettings(**base, heartbeat_seconds=20)
    with pytest.raises(ValueError, match="shorter"):
        WorkerSettings(**base, heartbeat_seconds=60)


def test_work_never_begins_on_another_branch_or_in_another_folder(tmp_path):
    from worker_node.worktrees import Worktree
    make_repo(tmp_path)
    (tmp_path / "photos").mkdir()
    plan = dict(root_path="demo", worktree_path="t/a1", work_branch="wip/r1/main", base_ref="main", base_sha=None)
    Worktree(tmp_path, SimpleNamespace(**plan))
    with pytest.raises(UnsafePath, match="no repository named"):
        Worktree(tmp_path, SimpleNamespace(**{**plan, "root_path": "photos"}))
    with pytest.raises(GitError, match="wip/"):
        Worktree(tmp_path, SimpleNamespace(**{**plan, "work_branch": "ckpt/r1/main-a1"})).create()


def test_a_pc_that_is_switched_off_stops_writing():
    """A PC that was switched off must stop writing at once."""
    from worker_node.saved_answers import Answers
    from worker_node.schemas import LeaseLost
    jobs = SimpleNamespace(compute_enabled=True)
    answers = Answers(jobs, None)
    answers._check()
    jobs.compute_enabled = False
    with pytest.raises(LeaseLost, match="disabled"):
        answers._check()


def test_a_removed_or_blocked_run_makes_no_work_and_no_calls(env):  # noqa: F811
    """Its waiting tasks are neither moved to another model nor flagged as needing a key."""
    from coordinator import hierarchy, provider_runner
    app, client, _ = env
    first, second = provider(client), provider(client, label="q")
    lists = {"developer": [{"provider_id": first, "model": None}, {"provider_id": second, "model": None}]}
    run_id = client.post("/runs", json={"topic": "t", "role_models": lists}, headers=DASH).json()["run_id"]
    task = lambda: get(client, f"/runs/{run_id}")["tasks"][0]["provider_id"]  # noqa: E731
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET removed_at = 1")
        hierarchy.unstick(conn, {first})
        provider_runner._flag_held(conn)
        assert conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0] == 0
        conn.execute("UPDATE runs SET removed_at = NULL, stage = 'BLOCKED'")
        hierarchy.unstick(conn, {first})
        assert conn.execute("SELECT provider_id FROM tasks").fetchone()[0] == first
        conn.execute("UPDATE runs SET stage = 'FAN_OUT'")
        hierarchy.unstick(conn, {first})
    assert task() == second


def test_only_the_holder_of_the_lease_moves_a_task_on(client, app):
    from repo_helpers import enable
    run_id, held = at_work(client, app)
    enable(client, "other")
    task_id, lease = held["task"]["task_id"], held["lease"]["lease_id"]
    move = lambda node, lease: client.post(f"/tasks/{task_id}/advance", json={"node_id": node, "lease_id": lease, "to_stage": "ISOLATE"}, headers=WORKER).status_code  # noqa: E731
    beat = lambda node: client.post(f"/nodes/{node}/heartbeat", json={"lease_ids": [lease]}, headers=WORKER).json()["active_lease_ids"]  # noqa: E731
    assert move("other", lease) == 409 and move("pc", "guessed") == 409 and beat("other") == []
    assert get(client, f"/runs/{run_id}")["tasks"][0]["stage"] == "FAN_OUT"
    assert move("pc", lease) == 200 and beat("pc") == [lease]


def test_one_pcs_heartbeat_keeps_only_its_own_leases(client, app):
    _, held = at_work(client, app)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = expires_at - 30")
        before = conn.execute("SELECT expires_at FROM leases").fetchone()[0]
    client.post("/nodes/pc/heartbeat", json={"lease_ids": ["someone elses"]}, headers=WORKER)
    with app.state.db.transaction() as conn:
        assert conn.execute("SELECT expires_at FROM leases").fetchone()[0] == before


def test_a_link_to_the_repos_own_git_folder_is_refused(tmp_path):
    """The link's target is inside the folder, so only looking for links helps: hooks there would run as programs."""
    from worker_node.paths import inside
    make_repo(tmp_path)
    try:
        (tmp_path / "demo" / "notes").symlink_to(tmp_path / "demo" / ".git", target_is_directory=True)
    except OSError:
        pytest.skip("links need more rights here")
    with pytest.raises(UnsafePath, match="link"):
        inside(tmp_path / "demo", "notes/hooks/pre-commit")


def test_hidden_files_without_a_telling_name_stay_hidden(tmp_path):
    (tmp_path / ".diary").write_text("x")
    (tmp_path / ".notes").mkdir()
    (tmp_path / ".notes" / "a.txt").write_text("x")
    (tmp_path / "seen.txt").write_text("x")
    assert desk_trees.FolderTree(tmp_path).tracked() == ["seen.txt"]


@pytest.mark.parametrize("says, code, words", [("VERSION", 0, ""), ("VERSION windows-drives", 0, "not apart"), ("old", 0, "another version"), ("", 0, "another version"),
                                              ("VERSION", 1, "did not work")])
def test_the_separate_box_is_used_only_if_it_says_that_it_is_one(monkeypatch, says, code, words):
    from worker_node import box
    monkeypatch.setattr(box, "call", lambda *a, **k: ["wsl"])
    monkeypatch.setattr(box.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code, stdout=says.replace("VERSION", box.VERSION).encode(), stderr=b""))
    found = box.problem()
    assert (words in found and found) if words else found == ""


def test_an_archived_or_missing_repo_is_not_published(tmp_path):
    made = []
    github = SimpleNamespace(repo=lambda name: made.append(name) or {"archived": True, "private": False})
    make_repo(tmp_path)
    ask = lambda name: Publisher(tmp_path, "t", github, tmp_path / "state", "nowhere").run(  # noqa: E731
        SimpleNamespace(root_path=name, github="o/n", job_id="j", kind="publish", default_branch="main"))["message"]
    assert "no repo folder" in ask("other") and made == []
    assert "archived" in ask("demo") and not (tmp_path / "state").exists()


def test_a_retry_never_moves_its_start_and_a_report_must_name_its_branch(client, app):
    from repo_helpers import enable, register, repo_run
    from coordinator import leases, repos
    enable(client)
    run_id = repo_run(client, register(client), chain_reviews=False)
    task_id = get(client, f"/runs/{run_id}")["tasks"][0]["task_id"]
    with app.state.db.transaction() as conn:
        task = lambda: leases.get_task(conn, task_id)  # noqa: E731
        with pytest.raises(leases.LeaseError, match="different branch"):
            repos.record_base(conn, task(), "wip/other/main", "a" * 40)
        repos.record_base(conn, task(), task().work_branch, "a" * 40)
        repos.record_base(conn, task(), task().work_branch, "a" * 40)
        with pytest.raises(leases.LeaseError, match="different base"):
            repos.record_base(conn, task(), task().work_branch, "b" * 40)
        assert task().base_sha == "a" * 40


def test_changing_one_plans_branch_leaves_other_plans_alone(env):  # noqa: F811
    from test_schematics import session
    _, client, _ = env
    sid, ids = two(client)
    other = session(client, {"parts": [{"id": "a", "goal": "g"}]}, repo_id=ids[0])
    call(client, "PATCH", f"/schematics/{sid}/sources/{ids[1]}", {"base_ref": "release"}, 200)
    names = lambda s: {x["repo_id"]: x["base_ref"] for x in get(client, f"/schematics/{s}")["sources"]}  # noqa: E731
    assert names(sid)[ids[1]] == "release" and names(sid)[ids[0]] != "release" and "release" not in names(other).values()


def test_a_role_that_one_pc_gives_up_stays_with_the_others(client):
    from repo_helpers import enable
    for name in ("pc", "other"):
        enable(client, name, roles=("developer", "tester"))
    client.post("/nodes/register", json={"node_id": "pc", "hardware": {}, "roles": ["developer"]}, headers=WORKER)
    roles = {n["node_id"]: sorted(n["roles"]) for n in client.get("/nodes", headers=DASH).json()}
    assert roles == {"pc": ["developer"], "other": ["developer", "tester"]}
