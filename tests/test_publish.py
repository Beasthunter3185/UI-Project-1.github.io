"""Publishing to GitHub: a real worker run, a real push into a local stand-in for GitHub."""
import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from conftest import DASH, WORKER
from fastapi.testclient import TestClient
from repo_helpers import GOOD, Runner, enable, make_repo, register, repo_run, sh, work

from coordinator import leases, publish
from coordinator.config import Settings, load_settings
from coordinator.main import create_app
from coordinator.publish_models import PublisherJob, ReadyPart, github_name
from publisher import bare
from publisher.__main__ import Publisher, poll
from publisher.github import GitHub

PUB = {"Authorization": "Bearer test-publisher"}
URL = "https://github.com/octo/demo"
TOKEN = "github_pat_SECRET0123456789"


@pytest.fixture
def app(tmp_path, runs_root):
    return create_app(Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                               publisher_auth_token="test-publisher"),
                      db_path=tmp_path / "state.db", runs_root=runs_root)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


class Hub:
    """GitHub's API, as far as the publisher uses it."""

    def __init__(self):
        self.prs, self.calls, self.fail = [], [], None

    def __call__(self, request):
        self.calls.append(request)
        if self.fail and request.method == "POST":
            return httpx.Response(self.fail, json={"message": "Draft pull requests are not supported"})
        if request.url.path.endswith("/pulls"):
            if request.method == "GET":
                return httpx.Response(200, json=self.prs)
            self.prs.append({"html_url": f"{URL}/pull/{len(self.prs) + 7}", **json.loads(request.content)})
            return httpx.Response(201, json=self.prs[-1])
        return httpx.Response(200, json={"private": False, "archived": False})


@pytest.fixture
def world(app, client, tmp_path):
    """A finished repo run, a stand-in remote that has the first commit, and a publisher."""
    path = make_repo(tmp_path / "repos")
    remote = tmp_path / "remote.git"
    sh(tmp_path, "clone", "-q", "--bare", str(path), str(remote))
    repo_id = register(client, url=URL)
    enable(client)
    run_id = repo_run(client, repo_id, chain_reviews=False)
    work(app, tmp_path, Runner(GOOD))
    hub = Hub()
    publisher = Publisher(tmp_path / "repos", TOKEN, GitHub(TOKEN, httpx.MockTransport(hub)),
                          tmp_path / "state", str(remote))
    http = TestClient(app, headers=PUB)
    return dict(path=path, remote=remote, repo_id=repo_id, run_id=run_id, hub=hub, publisher=publisher, http=http)


def view(client):
    return client.get("/publish", headers=DASH).json()


def ask(client, **extra):
    part = view(client)["ready"][0]
    return client.post("/publish", json={"task_id": part["task_id"], **extra}, headers=DASH)


def branches(remote):
    return sh(remote, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()


def test_click_to_draft_pull_request(client, world):
    main = sh(world["remote"], "rev-parse", "main")
    part = view(client)["ready"][0]
    assert part["branch"] == f"agent/{world['run_id'][:12]}/main" and part["github"] == "octo/demo"
    assert not poll(world["http"], world["publisher"])  # Nothing goes out without a click.
    assert ask(client).status_code == 201
    assert ask(client).status_code == 409  # Already waiting.
    assert poll(world["http"], world["publisher"])
    job = view(client)["jobs"][0]
    assert job["status"] == "done" and job["pr_url"] == f"{URL}/pull/7", job
    assert sorted(branches(world["remote"])) == [part["branch"], "main"]
    assert sh(world["remote"], "rev-parse", "main") == main
    assert sh(world["remote"], "rev-parse", part["branch"]) == part["head_sha"]
    pr = world["hub"].prs[0]
    assert pr["draft"] is True and pr["base"] == "main" and pr["head"] == part["branch"]
    # Published once: no longer offered, also not to a page that still shows the button.
    assert view(client)["ready"] == []
    assert client.post("/publish", json={"task_id": part["task_id"]}, headers=DASH).status_code == 409
    # Doing the same job twice, after a lost answer, still makes no second pull request.
    again = PublisherJob(job_id="x", kind="publish", github=part["github"], root_path="demo", default_branch="main",
                         source_branch=f"ckpt/{world['run_id']}/main-a1", head_sha=part["head_sha"],
                         branch=part["branch"], open_pr=True, title="t")
    assert world["publisher"].run(again)["ok"] and len(world["hub"].prs) == 1
    # Another GitHub address is another place, so it is offered again.
    client.patch(f"/repos/{world['repo_id']}", json={"url": "https://github.com/octo/other"}, headers=DASH)
    assert len(view(client)["ready"]) == 1


def test_check_connection_sends_nothing(client, world):
    assert client.post("/publish/check", json={"repo_id": world["repo_id"]}, headers=DASH).status_code == 201
    poll(world["http"], world["publisher"])
    job = view(client)["jobs"][0]
    assert job["status"] == "done" and "public" in job["message"]
    assert branches(world["remote"]) == ["main"] and view(client)["online"]


def test_failed_pull_request_says_that_the_branch_is_up(client, world):
    world["hub"].fail = 422
    ask(client), poll(world["http"], world["publisher"])
    job = view(client)["jobs"][0]
    assert job["status"] == "failed" and "Pushed 1 commit" in job["message"] and "Draft" in job["message"]
    assert len(view(client)["ready"]) == 1  # Still offered, to try again.


def test_only_a_waiting_request_can_be_cancelled(client, world):
    job_id = ask(client).json()["job_id"]
    path = f"/publish/jobs/{job_id}/cancel"
    assert client.post(path, headers=PUB).status_code in (401, 403)
    assert client.post(path, headers=DASH).status_code == 204
    assert view(client)["jobs"] == [] and not poll(world["http"], world["publisher"])
    assert client.post(path, headers=DASH).status_code == 404
    job_id = ask(client).json()["job_id"]  # Nothing is left in the way of a new one.
    assert world["http"].post("/publisher/claim", json={"folders": ["demo"]}).json()["job"]
    assert client.post(f"/publish/jobs/{job_id}/cancel", headers=DASH).status_code == 409


def test_tidying_up_keeps_what_was_published(client, world, app):
    ask(client), poll(world["http"], world["publisher"])
    client.post("/publish/check", json={"repo_id": world["repo_id"]}, headers=DASH)
    poll(world["http"], world["publisher"])
    with app.state.db.transaction() as conn:
        for number, message in enumerate(("no folder", publish.NO_ANSWER)):
            conn.execute("INSERT INTO publish_jobs (job_id, kind, repo_id, repo_name, github, status, message, "
                         "created_at, claimed_at, finished_at) VALUES (?, 'check', 'r', 'n', 'o/n', 'failed', ?, 1, 1, ?)",
                         (f"old{number}", message, time.time()))
    assert client.post("/publish/clear", headers=DASH).status_code == 204
    left = view(client)
    assert [(j["kind"], j["status"]) for j in left["jobs"]] == [("publish", "done"), ("check", "failed")]
    assert left["jobs"][1]["message"] == publish.NO_ANSWER  # Its answer may still arrive.
    assert left["ready"] == []


def _agent_commit(path: Path, name: str, text="x\n"):
    (path / name).parent.mkdir(parents=True, exist_ok=True)
    (path / name).write_text(text)
    sh(path, "add", "-A")
    done = subprocess.run(["git", "-c", "user.name=a", "-c", f"user.email={bare.AGENT_EMAIL}",
                           "commit", "-q", "-m", "x"], cwd=path, capture_output=True)
    assert done.returncode == 0
    return sh(path, "rev-parse", "HEAD")


def _copy(world, tmp_path):
    return bare.BareCopy(tmp_path / "copy.git", str(world["remote"]), TOKEN, "main")


def test_unpublished_own_commits_never_go_along(world, tmp_path):
    path = world["path"]
    (path / "private.txt").write_text("mine\n")
    sh(path, "add", "-A"), sh(path, "commit", "-q", "-m", "not on GitHub")
    head = _agent_commit(path, "a.txt")
    copy = _copy(world, tmp_path)
    copy.bring(path, "main", head)
    with pytest.raises(bare.PublishError, match="Push those yourself first"):
        copy.inspect(head)


@pytest.mark.parametrize("name", [".github/workflows/x.yml", ".GitHub/CODEOWNERS"])
def test_github_folder_is_refused_even_if_removed_again(world, tmp_path, name):
    path = world["path"]
    _agent_commit(path, name)
    shutil.rmtree(path / name.split("/")[0])
    head = _agent_commit(path, "a.txt")
    copy = _copy(world, tmp_path)
    copy.bring(path, "main", head)
    with pytest.raises(bare.PublishError, match="never published"):
        copy.inspect(head)


def test_wrong_commit_other_branches_and_diverged_work(world, tmp_path):
    path, copy = world["path"], _copy(world, tmp_path)
    head = _agent_commit(path, "a.txt")
    with pytest.raises(bare.PublishError, match="not the commit"):
        copy.bring(path, "main", "a" * 40)
    for branch in ("main", "wip/x"):
        with pytest.raises(bare.PublishError, match="only agent/"):
            copy.push(head, branch)
    copy.push(head, "agent/r/main")
    sh(path, "reset", "-q", "--hard", "HEAD~1")
    other = _agent_commit(path, "b.txt")
    copy.bring(path, "main", other)
    with pytest.raises(bare.PublishError, match="push failed"):  # Never overwritten.
        copy.push(other, "agent/r/main")
    assert sh(world["remote"], "rev-parse", "agent/r/main") == head


def test_token_stays_out_of_commands_messages_and_replies(client, world, tmp_path, monkeypatch):
    seen, real = [], subprocess.run
    monkeypatch.setattr(bare.subprocess, "run", lambda cmd, **kw: (seen.append((cmd, kw["env"])), real(cmd, **kw))[1])
    ask(client), poll(world["http"], world["publisher"])
    assert seen and not any(TOKEN in " ".join(cmd) for cmd, _ in seen)
    local = [env for cmd, env in seen if str(tmp_path / "repos" / "demo") in cmd]
    assert local and all("GIT_CONFIG_COUNT" not in env for env in local)  # Not while reading the agents' repo.
    assert world["publisher"]._clean(f"x {TOKEN} y") == "x [token] y"
    assert TOKEN not in client.get("/publish", headers=DASH).text


def test_only_completed_runs_and_known_addresses(client, world):
    task = view(client)["ready"][0]["task_id"]
    client.post("/runs/remove", json={"run_ids": [world["run_id"]]}, headers=DASH)
    assert view(client)["ready"] == []
    assert client.post("/publish", json={"task_id": task}, headers=DASH).status_code == 409
    client.post("/runs/restore", json={"run_ids": [world["run_id"]]}, headers=DASH)
    assert ask(client).status_code == 201  # Removed after the click: refused at the claim.
    client.post("/runs/remove", json={"run_ids": [world["run_id"]]}, headers=DASH)
    assert not poll(world["http"], world["publisher"])
    assert "removed" in view(client)["jobs"][0]["message"] and branches(world["remote"]) == ["main"]
    second = register(client, "plain")
    assert client.post("/publish/check", json={"repo_id": second}, headers=DASH).status_code == 409
    fixed = client.patch(f"/repos/{second}", json={"url": URL}, headers=DASH).json()
    assert fixed["url"] == URL and fixed["allow_cloud_review"] is False
    open_run = repo_run(client, world["repo_id"], chain_reviews=False)
    queued = client.get(f"/runs/{open_run}", headers=DASH).json()["tasks"][0]["task_id"]
    assert client.post("/publish", json={"task_id": queued}, headers=DASH).status_code == 409


def test_old_requests_expire(client, world, app):
    ask(client)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE publish_jobs SET created_at = created_at - ?", (publish.EXPIRE_SECONDS + 1,))
    assert not poll(world["http"], world["publisher"])
    assert view(client)["jobs"][0]["status"] == "failed" and branches(world["remote"]) == ["main"]


def test_tokens_open_only_their_own_doors(client, world):
    claim = {"json": {"folders": []}}
    assert client.post("/publisher/claim", headers=PUB, **claim).json() == {"job": None}
    for other in (DASH, WORKER):
        assert client.post("/publisher/claim", headers=other, **claim).status_code == 403
    for path in ("/publish", "/runs", "/nodes", "/repos"):
        assert client.get(path, headers=PUB).status_code == 403
    assert client.get("/publish", headers=WORKER).status_code == 403


def test_publisher_token_is_optional_but_distinct(monkeypatch, tmp_path, runs_root):
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "a"), monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "b")
    monkeypatch.delenv("PUBLISHER_AUTH_TOKEN", raising=False)
    settings = load_settings()
    assert settings.publisher_auth_token is None
    with TestClient(create_app(settings, db_path=tmp_path / "o.db", runs_root=runs_root)) as c:
        for value in ("Bearer None", "Bearer ", "Bearer x"):
            assert c.post("/publisher/claim", json={"folders": []}, headers={"Authorization": value}).status_code == 401
    monkeypatch.setenv("PUBLISHER_AUTH_TOKEN", "b")
    with pytest.raises(RuntimeError):
        load_settings()


@pytest.mark.parametrize("url, name", [
    (URL, "octo/demo"), (URL + ".git", "octo/demo"), ("https://gitlab.com/a/b", None), (None, None),
    ("https://github.com/a/b/c", None), ("https://github.com/a/..", None)])
def test_github_names(url, name):
    assert github_name(url) == name


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_logic_under_node():
    script = """
const G = require(process.argv[1]), assert = require("assert");
const part = { task_id: "t", github: "a/b" }, job = (status) => [{ task_id: "t", status }];
assert(G.partState(part, []).canPublish && !G.partState({ task_id: "t", github: null }, []).canPublish);
assert(!G.partState(part, job("running")).canPublish);
assert(G.partState(part, job("failed")).canPublish);
assert(G.link("https://github.com/a/b/pull/7") && !G.link("javascript:alert(1)") && !G.link("https://github.com.evil/a/pull/7"));
assert(G.badge({ configured: false }).includes("PUBLISHER_AUTH_TOKEN") && G.badge({ configured: true, online: true }) === "Publisher is running.");
"""
    asset = Path(__file__).resolve().parents[1] / "dashboard" / "github.js"
    done = subprocess.run(["node", "-e", script, str(asset)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_a_waiting_request_says_why(client, app):
    wrong = register(client, "wrong-folder", url=URL)
    client.post("/publish/check", json={"repo_id": wrong}, headers=DASH).raise_for_status()

    def message():
        return client.get("/publish", headers=DASH).json()["jobs"][0]["message"]

    assert "not running" in message()
    claim = lambda *names: client.post("/publisher/claim", json={"folders": list(names)}, headers=PUB).json()["job"]
    assert claim("demo", "other") is None
    assert "no git repo called 'wrong-folder'" in message() and "demo, other" in message()
    assert client.get("/publish", headers=DASH).json()["folders"] == ["demo", "other"]
    app.state.publisher_seen -= 60  # It stopped: what it saw then says nothing now.
    assert client.get("/publish", headers=DASH).json()["folders"] is None and "not running" in message()
    # Fixing the folder afterwards is enough: the same request is then taken.
    assert claim("wrong-folder")["kind"] == "check"


def test_a_removed_repo_leaves_no_puzzle(client):
    repo_id = register(client, "gone", url=URL)
    client.post("/publish/check", json={"repo_id": repo_id}, headers=DASH).raise_for_status()
    assert client.delete(f"/repos/{repo_id}", headers=DASH).status_code == 204
    assert "removed" in client.get("/publish", headers=DASH).json()["jobs"][0]["message"]


def test_the_pull_request_says_what_you_accepted(app, client, tmp_path):
    make_repo(tmp_path / "repos")
    enable(client, roles=("developer", "tester"))
    run_id = repo_run(client, register(client, url=URL))
    work(app, tmp_path, Runner(GOOD))
    work(app, tmp_path, Runner("PROBLEMS:\n1. Maybe subtract.\nVERDICT: BLOCK"))
    [review] = client.get(f"/runs/{run_id}", headers=DASH).json()["blocked_reviews"]
    client.post(f"/runs/{run_id}/accept-review", headers=DASH, json={
        "task_id": review["task_id"], "attempt": 1, "reason": "Adding is right, @octo `see` #12"})
    work_id = client.get(f"/runs/{run_id}", headers=DASH).json()["tasks"][0]["task_id"]
    with app.state.db.transaction() as conn:
        task = leases.get_task(conn, work_id)
        part = ReadyPart(task_id=task.task_id, run_id=run_id, topic="t", part="main", repo_name="demo",
                         github="octo/demo", default_branch="main", branch="b", head_sha="0" * 40)
        body = publish._body(conn, part, task)
    assert "The tester blocked this work. The operator accepted it anyway: `Adding is right, @octo 'see' #12`" in body


def test_work_that_changed_after_the_click_is_not_sent(app, client, world):
    ask(client)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE publish_jobs SET head_sha = ?", ("b" * 40,))  # What you saw is not what is there now.
    assert not poll(world["http"], world["publisher"])
    job = view(client)["jobs"][0]
    assert job["status"] == "failed" and "changed after you clicked" in job["message"] and branches(world["remote"]) == ["main"]


def test_a_result_counts_once_and_only_for_a_request_that_was_taken(client, world):
    job_id = ask(client).json()["job_id"]
    result = {"ok": True, "message": "Pushed", "pr_url": None}
    path = f"/publisher/jobs/{job_id}/result"
    assert world["http"].post(path, json=result).status_code == 409  # Nobody has taken it yet.
    assert poll(world["http"], world["publisher"])
    assert world["http"].post(path, json={**result, "ok": False, "message": "late"}).status_code == 409
    assert view(client)["jobs"][0]["status"] == "done"


def test_a_pull_request_address_of_another_repo_is_not_shown(client, world):
    """The dashboard turns it into a link."""
    ask(client)
    job_id = world["http"].post("/publisher/claim", json={"folders": ["demo"]}).json()["job"]["job_id"]
    send = lambda url: world["http"].post(f"/publisher/jobs/{job_id}/result", json={"ok": True, "message": "m", "pr_url": url}).status_code  # noqa: E731
    assert send("https://github.com/evil/demo/pull/1") == 409 and view(client)["jobs"][0]["pr_url"] is None
    assert send(f"{URL}/pull/1") == 204
