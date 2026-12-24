import asyncio
import subprocess

import httpx
import pytest
from conftest import DASH, WORKER
from test_runs import leased, new_run

from coordinator.models import Verdict
from worker_node import profiler, uploads
from worker_node.client import CoordinatorClient, CoordinatorError
from worker_node.config import WorkerSettings
from worker_node.executor import Executor, judge
from worker_node.jobs import Jobs
from worker_node.schemas import GpuInfo


class FakeRunner:
    def __init__(self, reply="answer"):
        self.reply = reply

    async def generate(self, prompt, model, check):
        check()
        return self.reply


def worker_settings(tmp_path):
    return WorkerSettings(coordinator_url="http://test", worker_auth_token="test-worker",
                          node_id="pc", output_dir=tmp_path / "output",
                          upload_retry_seconds=0)


def enable(client):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)


def add_task(client, run_id=None, **extra):
    body = {"topic": "t", "run_id": run_id, "payload": {"prompt": "p"}, **extra}
    return client.post("/tasks", json=body, headers=DASH).json()["task_id"]


def work(app, tmp_path, reply="answer", tweak=None, runner=None):
    """Claim one task and run the real worker executor against the real app."""
    async def go():
        client = CoordinatorClient("http://test", "test-worker", "pc")
        await client.aclose()
        client._http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=WORKER)
        if tweak:
            tweak(client)
        jobs = Jobs(60)
        jobs.compute_enabled = True
        claim = await client.claim()
        job = jobs.add(claim.lease.lease_id, claim.task.task_id, __import__("time").monotonic())
        await Executor(client, jobs, runner or FakeRunner(reply), worker_settings(tmp_path)).run(
            job, claim.task)
        await client.aclose()
        return claim.lease.lease_id

    return asyncio.run(go())


def detail(client, run_id):
    return client.get(f"/runs/{run_id}", headers=DASH).json()


def attempt(client, verdict):
    claim = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    if claim["task"] is None:
        return None
    body = {"node_id": "pc", "lease_id": claim["lease"]["lease_id"], "verdict": verdict,
            "reason": "bad | <script>\nsecond line"}
    reply = client.post(f"/tasks/{claim['task']['task_id']}/verdict", json=body, headers=WORKER)
    assert reply.status_code == 200
    return reply.json()


def test_worker_reports_capabilities(client, app, tmp_path, monkeypatch):
    from worker_node.agent import Agent

    agent = Agent(worker_settings(tmp_path), FakeRunner())
    agent._hardware = {"gpus": [{"vram_mb": 16000}, {"vram_mb": 20000}]}
    capabilities = agent._capabilities()
    assert capabilities == {"active_model": "llama3.2", "backend": "ollama", "vram_mb": 20000}

    async def send():
        api = agent.client
        await api._http.aclose()
        api._http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=WORKER)
        await api.register({}, **capabilities)
        await api.heartbeat([], **{**capabilities, "active_model": "qwen"})
        await api.aclose()

    asyncio.run(send())
    node = client.get("/nodes", headers=DASH).json()[0]
    assert (node["active_model"], node["backend"], node["vram_mb"]) == ("qwen", "ollama", 20000)


def test_gpu_detection_merges_and_survives_missing_tools(monkeypatch):
    def missing():
        raise FileNotFoundError("no tool")

    def broken():
        raise subprocess.CalledProcessError(1, "x")

    monkeypatch.setattr(profiler, "_nvidia_gpus", missing)
    monkeypatch.setattr(profiler, "_rocm_gpus", broken)
    monkeypatch.setattr(profiler, "_windows_gpus", lambda: [])
    assert profiler._detect_gpus() == []
    nvidia = GpuInfo(name="RTX 5070 Ti", vram_mb=16303)
    amd = GpuInfo(name="RX 7900 XT", vram_mb=20464)
    monkeypatch.setattr(profiler, "_nvidia_gpus", lambda: [nvidia])
    monkeypatch.setattr(profiler, "_windows_gpus", lambda: [nvidia, amd])
    assert profiler._detect_gpus() == [nvidia, amd]


def test_upload_uses_lease_headers_and_completes_run(client, app, tmp_path, runs_root):
    run_id = new_run(client)["run_id"]
    enable(client)
    task_id = add_task(client, run_id)
    lease_id = work(app, tmp_path)
    run = detail(client, run_id)
    assert (run["stage"], run["status"]) == ("REACH", "completed")
    assert run["tasks"][0]["verdict"] == "PASS"
    [artifact] = run["artifacts"]
    assert (artifact["node_id"], artifact["task_id"], artifact["role"]) == ("pc", task_id, "worker")
    local = tmp_path / "output" / f"{task_id}.json"
    assert (runs_root / artifact["rel_path"]).read_bytes() == local.read_bytes()
    summary = (runs_root / run["run_dir"] / "summary.md").read_text(encoding="utf-8")
    for expected in ("completed", "## Tasks", "PASS", artifact["sha256"], artifact["rel_path"]):
        assert expected in summary
    public = [str(run), summary, client.get(f"/tasks/{task_id}", headers=WORKER).text]
    with app.state.db.transaction() as conn:
        public += [row["data"] for row in conn.execute("SELECT data FROM events")]
    assert not any(lease_id in text for text in public)


@pytest.mark.parametrize("cause", ["network", "too_large"])
def test_failed_upload_keeps_local_copy(client, app, tmp_path, monkeypatch, cause):
    run_id = new_run(client)["run_id"]
    enable(client)
    task_id = add_task(client, run_id)
    calls = []

    async def unreachable(*args):
        calls.append(args)
        raise CoordinatorError("down")

    if cause == "too_large":
        monkeypatch.setattr(uploads, "MAX_ARTIFACT_BYTES", 10)
    work(app, tmp_path, tweak=lambda api: setattr(api, "upload", unreachable))
    run = detail(client, run_id)
    assert len(calls) == (uploads.ATTEMPTS if cause == "network" else 0)
    assert run["artifacts"] == [] and run["tasks"][0]["verdict"] == "WARN"
    assert run["status"] == "completed"
    assert (tmp_path / "output" / f"{task_id}.json").is_file()


def test_task_without_run_is_not_uploaded(client, app, tmp_path):
    enable(client)
    task_id = add_task(client)

    async def forbidden(*args):
        raise AssertionError("uploaded")

    work(app, tmp_path, tweak=lambda api: setattr(api, "upload", forbidden))
    assert client.get(f"/tasks/{task_id}", headers=DASH).json()["status"] == "done"
    assert (tmp_path / "output" / f"{task_id}.json").is_file()


def test_review_verdict_blocks_run(client, app, tmp_path):
    run_id = new_run(client)["run_id"]
    enable(client)
    add_task(client, run_id, payload={"prompt": "p", "review": True})
    work(app, tmp_path, reply="Unsafe.\n**VERDICT: BLOCK**")
    run = detail(client, run_id)
    assert (run["stage"], run["status"]) == ("BLOCKED", "needs_review")
    assert (run["tasks"][0]["status"], run["tasks"][0]["verdict"]) == ("failed", "BLOCK")
    assert len(run["artifacts"]) == 1


def test_judge():
    assert judge("  ", False)[0] == Verdict.FAIL
    assert judge("VERDICT: BLOCK", False)[0] == Verdict.PASS
    assert judge("ok\nverdict: fail.", True)[0] == Verdict.FAIL
    assert judge("VERDICT: PASS\nbut then more", True)[0] == Verdict.BLOCK


def test_retry_exhaustion_blocks_run(client, runs_root):
    run = client.post("/runs", json={"topic": "r", "max_retries": 1, "auto_fan_out": False}, headers=DASH).json()
    run_id = run["run_id"]
    enable(client)
    add_task(client, run_id)
    add_task(client, run_id)
    # Interrupted attempts are not failures.
    client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    first = attempt(client, "FAIL")
    assert (first["status"], first["verdict"], first["stage"]) == ("queued", "FAIL", "FAN_OUT")
    assert detail(client, run_id)["status"] == "running"
    assert attempt(client, "FAIL")["status"] == "failed"
    blocked = detail(client, run_id)
    assert (blocked["stage"], blocked["status"]) == ("BLOCKED", "needs_review")
    assert attempt(client, "PASS") is None  # The other task is not handed out.
    directory = runs_root / run["run_dir"]
    summary = (directory / "summary.md").read_text(encoding="utf-8")
    assert "needs_review" in summary and summary.count("| FAIL |") >= 2
    assert "bad \\| &lt;script> second line" in summary
    assert '"BLOCKED"' in (directory / "status.json").read_text(encoding="utf-8")


def test_verdict_needs_worker_token_and_lease(client):
    run_id = new_run(client)["run_id"]
    proof = leased(client, run_id)
    url = f"/tasks/{proof['X-Task-Id']}/verdict"
    body = {"node_id": "pc", "lease_id": proof["X-Lease-Id"], "verdict": "PASS"}
    assert client.post(url, json=body, headers=DASH).status_code == 403
    assert client.post(url, json={**body, "lease_id": "x"}, headers=WORKER).status_code == 409
    assert client.post(url, json={**body, "verdict": "MAYBE"}, headers=WORKER).status_code == 422
