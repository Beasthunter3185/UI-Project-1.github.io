import asyncio
from types import SimpleNamespace
import json

import httpx
import pytest
from conftest import DASH, WORKER
from test_runs import new_run
from test_swarm_loop import (FakeRunner, add_task, attempt, detail, enable, work,
                             worker_settings)

from worker_node.client import CoordinatorClient, CoordinatorError
from worker_node.executor import Executor
from worker_node.jobs import Jobs
from worker_node.outbox import Outbox
from worker_node.runner import OllamaRunner, RunnerError, TransientRunnerError


def pair(client, max_retries=1, **review_extra):
    """A run holding a work task and a review of it, with an enabled node."""
    body = {"topic": "r", "max_retries": max_retries, "auto_fan_out": False}
    run_id = client.post("/runs", json=body, headers=DASH).json()["run_id"]
    enable(client)
    parent = add_task(client, run_id)
    review = add_task(client, run_id, parent_task_id=parent,
                      payload={"prompt": "check", "review": True, **review_extra})
    return run_id, parent, review


def claim(client):
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()


def proof(claimed):
    return {"node_id": "pc", "lease_id": claimed["lease"]["lease_id"]}


def finish(client, claimed):
    url = f"/tasks/{claimed['task']['task_id']}/advance"
    for stage in ("ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"):
        body = {**proof(claimed), "to_stage": stage}
        assert client.post(url, json=body, headers=WORKER).status_code == 200


def judge_review(client, verdict, critique="Missing tests."):
    claimed = claim(client)
    body = {**proof(claimed), "verdict": verdict, "critique": critique}
    url = f"/tasks/{claimed['task']['task_id']}/verdict"
    return client.post(url, json=body, headers=WORKER).json()


def task(client, task_id):
    return client.get(f"/tasks/{task_id}", headers=DASH).json()


def test_review_fail_reworks_parent_until_cap(client, runs_root):
    run_id, parent, review = pair(client)
    first = claim(client)
    assert first["task"]["task_id"] == parent
    assert claim(client)["task"] is None  # The review waits for its parent.
    finish(client, first)
    judge_review(client, "FAIL")
    assert task(client, parent)["status"] == task(client, review)["status"] == "queued"
    assert task(client, parent)["payload"]["critique"] == "Missing tests."
    again = claim(client)
    assert (again["task"]["task_id"], again["task"]["attempt"]) == (parent, 2)
    finish(client, again)
    judge_review(client, "FAIL")  # Second rejection exceeds max_retries = 1.
    run = detail(client, run_id)
    assert (run["stage"], run["status"]) == ("BLOCKED", "needs_review")
    assert task(client, parent)["status"] == "failed"
    directory = runs_root / run["run_dir"]
    assert "needs_review" in (directory / "summary.md").read_text(encoding="utf-8")
    assert json.loads((directory / "status.json").read_text())["stage"] == "BLOCKED"


@pytest.mark.parametrize("flag,parent_status", [(False, "done"), (True, "queued")])
def test_block_reworks_only_when_allowed(client, flag, parent_status):
    run_id, parent, _ = pair(client, rework_on_block=flag)
    finish(client, claim(client))
    judge_review(client, "BLOCK")
    assert task(client, parent)["status"] == parent_status
    assert detail(client, run_id)["status"] == ("running" if flag else "needs_review")


def test_unblock(client, runs_root):
    run_id, parent, review = pair(client, max_retries=0)
    url = f"/runs/{run_id}/unblock"
    assert client.post(url, json={}, headers=DASH).status_code == 409  # Not blocked.
    finish(client, claim(client))
    judge_review(client, "FAIL")
    assert client.post(url, json={}, headers=WORKER).status_code == 403
    assert client.post("/runs/nope/unblock", json={}, headers=DASH).status_code == 404
    body = {"note": "try | again", "add_retries": 1}
    run = client.post(url, json=body, headers=DASH).json()
    assert (run["status"], run["max_retries"]) == ("running", 1)
    assert run["stage"] != "BLOCKED"
    assert task(client, parent)["status"] == task(client, review)["status"] == "queued"
    directory = runs_root / run["run_dir"]
    status = json.loads((directory / "status.json").read_text())
    assert status["last_unblock"]["note"] == "try | again"
    assert "try \\| again" in (directory / "summary.md").read_text(encoding="utf-8")
    assert claim(client)["task"]["task_id"] == parent


def test_review_sees_parent_output_and_parent_sees_critique(client, app, tmp_path):
    _, parent, _ = pair(client)
    prompts = []

    class Recording(FakeRunner):
        async def generate(self, prompt, model, check):
            prompts.append(prompt)
            return await super().generate(prompt, model, check)

    for reply in ("the draft", "Too short.\nVERDICT: FAIL", "better draft"):
        work(app, tmp_path, runner=Recording(reply))
    assert "Work to review:\nthe draft" in prompts[1]
    assert "Too short." in prompts[2]


def worker_api(app):
    api = CoordinatorClient("http://test", "test-worker", "pc")
    api._http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers=WORKER)
    return api


def sweep(app, tmp_path, enabled=True, tweak=None):
    async def go():
        api = worker_api(app)
        if tweak:
            tweak(api)
        jobs = Jobs(60)
        jobs.compute_enabled = enabled
        await Outbox(api, jobs, tmp_path / "output").sweep()
        await api.aclose()

    asyncio.run(go())


async def unreachable(*args):
    raise CoordinatorError("down")


def test_deferred_upload(client, app, tmp_path, runs_root):
    run_id = new_run(client)["run_id"]
    enable(client)
    task_id = add_task(client, run_id)
    work(app, tmp_path, tweak=lambda api: setattr(api, "upload", unreachable))
    marker = tmp_path / "output" / "pending" / f"{task_id}.json"
    assert marker.is_file() and detail(client, run_id)["status"] == "completed"
    sweep(app, tmp_path, enabled=False)
    sweep(app, tmp_path, tweak=lambda api: setattr(api, "upload", unreachable))
    assert marker.is_file() and detail(client, run_id)["artifacts"] == []
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    sweep(app, tmp_path)  # The coordinator says OFF even if the worker has not heard.
    assert marker.is_file()
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    sweep(app, tmp_path)
    [artifact] = detail(client, run_id)["artifacts"]
    local = (tmp_path / "output" / f"{task_id}.json").read_bytes()
    assert (runs_root / artifact["rel_path"]).read_bytes() == local
    assert not marker.exists()
    Outbox(None, None, tmp_path / "output").add(task_id, run_id, "worker")
    sweep(app, tmp_path)  # Already stored: idempotent.
    assert not marker.exists() and len(detail(client, run_id)["artifacts"]) == 1


def test_upload_lease_cannot_change_task_and_lapses(client, app, tmp_path):
    run_id = new_run(client)["run_id"]
    enable(client)
    task_id = add_task(client, run_id)
    finish(client, claim(client))
    url = f"/tasks/{task_id}/upload-lease"
    body = {"node_id": "pc", "sha256": "0" * 64}
    assert client.post(url, json=body, headers=DASH).status_code == 403
    grant = client.post(url, json=body, headers=WORKER).json()
    lease_id = grant["lease"]["lease_id"]
    verdict = {"node_id": "pc", "lease_id": lease_id, "verdict": "FAIL"}
    assert client.post(f"/tasks/{task_id}/verdict", json=verdict,
                       headers=WORKER).status_code == 409
    assert lease_id not in client.get(f"/tasks/{task_id}", headers=DASH).text
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = 0")
    assert task(client, task_id)["status"] == "done"  # Expiry must not requeue it.
    other = client.post(url, json={**body, "node_id": "x"}, headers=WORKER)
    assert other.status_code == 404
    Outbox(None, None, tmp_path / "output").add("gone", run_id, "worker")
    (tmp_path / "output" / "gone.json").write_text("{}")
    sweep(app, tmp_path)  # Unknown task: refused and dropped without raising.
    assert not list((tmp_path / "output" / "pending").glob("*.json"))


class Flaky(FakeRunner):
    def __init__(self, failures):
        super().__init__()
        self.failures, self.calls = failures, 0

    async def generate(self, prompt, model, check):
        self.calls += 1
        if self.calls <= self.failures:
            raise TransientRunnerError("connection refused")
        return "answer"


def test_transient_errors_back_off_then_release(client, app, tmp_path, monkeypatch):
    run_id = new_run(client)["run_id"]
    enable(client)
    task_id = add_task(client, run_id)
    delays = []
    real_sleep = asyncio.sleep

    async def record(seconds):
        delays.append(seconds)
        await real_sleep(0)

    # Only the executor's sleep: the app's own background loops sleep in this process too.
    monkeypatch.setattr("worker_node.executor.asyncio",
                        SimpleNamespace(**{**vars(asyncio), "sleep": record}))
    recovering = Flaky(2)
    work(app, tmp_path, runner=recovering)
    assert recovering.calls == 3 and [d for d in delays if d] == [2, 4]
    assert task(client, task_id)["status"] == "done"

    second = add_task(client, run_id)
    settings = worker_settings(tmp_path).model_copy(update={"generate_retry_seconds": 0})

    async def outages():
        api = worker_api(app)
        jobs = Jobs(60)
        jobs.compute_enabled = True
        executor = Executor(api, jobs, Flaky(99), settings)
        seen = []
        for _ in range(3):
            claimed = await api.claim()
            job = jobs.add(claimed.lease.lease_id, second, __import__("time").monotonic())
            await executor.run(job, claimed.task)
            with app.state.db.transaction() as conn:
                seen.append(conn.execute("SELECT failures FROM tasks WHERE task_id = ?",
                                         (second,)).fetchone()[0])
                conn.execute("UPDATE leases SET expires_at = 0")
        await api.aclose()
        return seen

    assert asyncio.run(outages()) == [0, 0, 1]


@pytest.mark.parametrize("status,kind", [(503, TransientRunnerError), (404, RunnerError),
                                         (None, TransientRunnerError)])
def test_ollama_error_classes(status, kind):
    def handler(request):
        if status is None:
            raise httpx.ConnectError("refused")
        return httpx.Response(status, text="no")

    async def go():
        runner = OllamaRunner("http://ollama")
        await runner.aclose()
        runner._http = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://ollama")
        await runner.generate("p", "m", lambda: None)

    with pytest.raises(kind) as caught:
        asyncio.run(go())
    assert type(caught.value) is kind


def test_repo_and_branch_validation(client, runs_root):
    good = {"topic": "t", "repo": "https://github.com/me/x.git", "base_branch": "main",
            "work_branch": "agent/fix-1", "commit_sha": "abc1234"}
    run = client.post("/runs", json=good, headers=DASH).json()
    assert run["branch"] == run["work_branch"] == "agent/fix-1"
    directory = runs_root / run["run_dir"]
    for name in ("summary.md", "status.json"):
        text = (directory / name).read_text(encoding="utf-8")
        assert all(v in text for v in (good["repo"], "main", "agent/fix-1", "abc1234"))
    for repo in ("git@github.com:me/x", "me/x"):
        assert client.post("/runs", json={"topic": "t", "repo": repo},
                           headers=DASH).status_code == 201
    bad = [{"repo": "https://user:secret@github.com/me/x"}, {"repo": "file:///etc/passwd"},
           {"repo": "https://github.com/me/x?token=1"}, {"repo": "me/ghp_" + "a" * 36},
           {"branch": "-rf"}, {"branch": "a..b"}, {"branch": "a b"}, {"base_branch": "x.lock"},
           {"branch": "main", "base_branch": "main"}, {"commit_sha": "zzz"},
           {"git_token": "x"}]
    for extra in bad:
        response = client.post("/runs", json={"topic": "t", **extra}, headers=DASH)
        assert response.status_code == 422, extra
